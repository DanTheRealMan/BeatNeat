"""Whether a quiet stretch or a short burst has a pitch (0.9.1)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.trim_songs import crowd, hiss, joined, pcm, silence, song

from beatneat.audio.edge_audio import levels_of
from beatneat.audio.edge_texture import EdgeSound
from beatneat.domain.edge_silence import Pitch, edge_quiet

np = pytest.importorskip("numpy")
pytestmark = pytest.mark.usefixtures("trim_song_cache")

if TYPE_CHECKING:
    from tests.trim_songs import Audio

_RATE = 44_100


def _chord(seconds: float, level_db: float, *, root: float = 220.0, rate: int = _RATE) -> Audio:
    time = np.arange(round(seconds * rate)) / rate
    sound: Audio = sum(
        (np.sin(2 * np.pi * root * share * time + share) for share in (1, 1.25, 1.5, 2)),
        np.zeros(len(time)),
    )
    edge = round(0.005 * rate)
    shape = np.minimum(1, np.minimum(np.arange(len(time)), np.arange(len(time))[::-1]) / edge)
    result: Audio = sound / np.sqrt(np.mean(sound**2)) * 10 ** (level_db / 20) * shape
    return result


def _pitch(audio: Audio, *, rate: int = _RATE) -> Pitch:
    sound = EdgeSound(pcm(audio, 1), rate, 1, len(audio))
    found = sound.pitch(0, len(audio) * 100 // rate)
    assert found is not None
    return found


@pytest.mark.parametrize("rate", [48_000, 44_100, 22_050, 11_025])
@pytest.mark.parametrize("seconds", [0.2, 0.6, 12.0])
@pytest.mark.parametrize("root", [130.0, 220.0, 880.0])
def test_a_note_and_a_chord_have_a_pitch(rate: int, seconds: float, root: float) -> None:
    found = _pitch(_chord(seconds, -62, root=root, rate=rate), rate=rate)
    assert found.tone + found.hum > 0.8
    assert found.tone > 0.5


@pytest.mark.parametrize("rate", [48_000, 44_100, 22_050, 11_025])
def test_noise_and_clicks_have_none(rate: int) -> None:
    assert _pitch(hiss(1, 8, -70, rate=rate), rate=rate).tone < 0.05
    assert _pitch(crowd(1, 3, rate=rate), rate=rate).tone < 0.05
    for seed in range(8):
        pop = np.exp(-np.arange(round(0.01 * rate)) / (0.002 * rate))
        pop = pop * np.random.default_rng(seed).standard_normal(len(pop)) * 0.2
        alone = joined(silence(0.02, rate=rate), pop, silence(0.02, rate=rate))
        found = _pitch(alone, rate=rate)
        assert found.tone + found.hum < 0.4


def test_mains_hum_is_told_apart_from_a_note() -> None:
    time = np.arange(5 * _RATE) / _RATE
    hum = 0.002 * np.sin(2 * np.pi * 50 * time) + 0.001 * np.sin(2 * np.pi * 150 * time)
    found = _pitch(hum + hiss(2, 5, -80))
    # Its third harmonic is in the range of notes, and only leaves a doubt.
    assert found.hum > 0.7 and found.tone < 0.5


def test_the_end_is_heard_from_the_files_last_samples() -> None:
    audio = joined(song(1, 5), silence(3), _chord(0.2, -12), silence(1))
    kept = pcm(audio, 2)[-4 * _RATE * 4 :]
    sound = EdgeSound(kept, _RATE, 2, len(audio), at_end=True)
    note = sound.pitch(100, 120)
    assert note is not None and note.tone > 0.5
    quiet = sound.pitch(0, 90)
    assert quiet == Pitch(0.0)
    # What was not kept is not heard.
    assert sound.pitch(380, 420) is None


def _quiet(audio: Audio, *, at_end: bool = False) -> tuple[float, str | None, int] | None:
    data = pcm(audio, 1)
    levels = list(levels_of(data, _RATE, 1))
    sound = EdgeSound(data, _RATE, 1, len(audio), at_end=at_end)
    found = edge_quiet(levels[::-1] if at_end else levels, sound=sound).silence(-60)
    return None if found is None else (round(found.seconds, 1), found.doubt, found.clicks)


def test_a_dry_note_after_a_pause_belongs_to_the_song() -> None:
    stop = _chord(0.2, -12)
    assert _quiet(joined(song(1, 60), silence(3), stop), at_end=True) is None
    assert _quiet(joined(stop, silence(3), song(1, 60))) is None
    short = _chord(0.03, -12)
    assert _quiet(joined(song(1, 60), silence(3), short), at_end=True) is None
    # What is silent after it can still go.
    found = _quiet(joined(song(1, 60), silence(3), stop, silence(4)), at_end=True)
    assert found == (4.0, None, 0)


def test_a_click_is_passed_over_and_counted() -> None:
    pop = np.random.default_rng(3).standard_normal(round(0.004 * _RATE)) * 0.2
    assert _quiet(joined(silence(3), pop, silence(2), song(1, 60))) == (5.0, None, 1)


@pytest.mark.parametrize("level", [-62, -66, -78])
def test_a_held_quiet_chord_is_music(level: float) -> None:
    assert _quiet(joined(_chord(12, level), song(1, 60))) is None


def test_a_quiet_recording_keeps_its_quietest_bar() -> None:
    quiet_song = song(1, 60) * 10 ** ((-56 + 16) / 20)
    assert _quiet(joined(_chord(8, -87), quiet_song)) is None


def test_a_trace_of_a_tone_and_hum_are_in_doubt() -> None:
    floor = hiss(1, 6, -70)
    assert _quiet(joined(floor, song(1, 60))) == (6.0, None, 0)
    assert _quiet(joined(floor + _chord(6, -76), song(1, 60))) == (6.0, "tone", 0)
    time = np.arange(6 * _RATE) / _RATE
    hum = 10 ** (-66 / 20) * np.sin(2 * np.pi * 60 * time)
    assert _quiet(joined(floor * 0.3 + hum, song(1, 60))) == (6.0, "hum", 0)
