"""What counts as silence at the start and end of a song (0.9.1)."""

from __future__ import annotations

import random

import pytest

from beatneat.domain.edge_silence import (
    DIGITAL_ZERO_DB,
    edge_quiet,
    edge_silence,
    quiet_pauses,
    song_level,
    sound_at_edge,
)

_MUSIC = -18.0


def _flat(seconds: float, level: float, spread: float = 0.4, seed: int = 1) -> list[float]:
    noise = random.Random(seed)
    return [level + noise.uniform(-spread, spread) for _ in range(round(seconds * 100))]


def _zeros(seconds: float) -> list[float]:
    return [DIGITAL_ZERO_DB] * round(seconds * 100)


def _fade(seconds: float, start: float, end: float) -> list[float]:
    count = round(seconds * 100)
    return [start + (end - start) * index / count for index in range(count)]


def test_digital_silence_before_the_music_is_found_to_the_frame() -> None:
    found = edge_silence(_zeros(4.2) + _flat(20, _MUSIC), level_db=-60)
    assert found is not None
    assert found.seconds == pytest.approx(4.2, abs=0.011)
    assert (found.kind, found.clicks, found.certain) == ("digital", 0, True)


def test_a_steady_noise_floor_counts_as_near_silence_and_is_less_certain() -> None:
    found = edge_silence(_flat(6, -68) + _flat(20, _MUSIC), level_db=-60)
    assert found is not None
    assert found.kind == "near"
    assert found.seconds == pytest.approx(6, abs=0.05)
    assert not found.certain


def test_hiss_louder_than_the_chosen_level_is_left_alone() -> None:
    levels = _flat(6, -52) + _flat(20, _MUSIC)
    assert edge_silence(levels, level_db=-60) is None
    found = edge_silence(levels, level_db=-48)
    assert found is not None and found.kind == "near"


@pytest.mark.parametrize("floor", [DIGITAL_ZERO_DB, -95.0, -75.0])
def test_a_fade_is_kept_until_it_has_reached_the_floor(floor: float) -> None:
    # The end of a song, outermost first: the floor, then the fade backwards into the music.
    settled = _flat(5, floor, 0.0 if floor == DIGITAL_ZERO_DB else 0.4)
    fade = _fade(10, max(floor, -96.0), _MUSIC)
    found = edge_silence(settled + fade + _flat(20, _MUSIC), level_db=-60)
    assert found is not None
    # Nothing over the floor's own margin is cut, though the fade stays under -60 dB for seconds.
    audible = next(i for i, level in enumerate(fade) if level > max(floor + 7, -84))
    assert 4.9 <= found.seconds <= 5 + (audible + 1) / 100


def test_a_fade_that_never_settles_is_not_silence() -> None:
    assert edge_silence(_fade(8, -82, _MUSIC) + _flat(20, _MUSIC), level_db=-60) is None
    assert edge_silence(_fade(9, -70, -58) + _flat(20, _MUSIC), level_db=-55) is None


def test_quiet_music_under_the_level_is_not_silence() -> None:
    noise = random.Random(4)
    phrase = [-64 + 7 * ((index // 35) % 3 - 1) + noise.uniform(-1, 1) for index in range(900)]
    assert edge_silence(phrase + _flat(20, -30), level_db=-55) is None


def test_a_quiet_recording_keeps_its_own_music() -> None:
    # The song itself plays at -50 dB: what is 20 dB quieter belongs to it.
    assert edge_silence(_flat(5, -70) + _flat(20, -50), level_db=-60) is None


@pytest.mark.parametrize("place", [0.0, 2.0])
def test_a_click_alone_is_not_music(place: float) -> None:
    levels = _zeros(place) + _flat(0.04, -20) + _zeros(5 - place) + _flat(20, _MUSIC)
    found = edge_silence(levels, level_db=-60)
    assert found is not None
    assert found.seconds == pytest.approx(5.04, abs=0.02)
    assert (found.clicks, found.certain) == (1, False)


def test_one_measurement_answers_every_chosen_level() -> None:
    """Changing the setting reads no file again."""

    levels = _zeros(2) + _flat(6, -62) + _flat(20, _MUSIC)
    quiet = edge_quiet(levels)
    assert quiet.digital is not None and quiet.near is not None
    assert quiet.digital.seconds == pytest.approx(2, abs=0.02)
    assert quiet.near.seconds == pytest.approx(8, abs=0.05)
    assert quiet.silence(-60) == quiet.near
    assert quiet.silence(-70) == quiet.digital


def test_a_count_in_belongs_to_the_song() -> None:
    sticks = (_flat(0.05, -20) + _zeros(0.45)) * 4
    found = edge_silence(_zeros(4) + sticks + _flat(20, _MUSIC), level_db=-60)
    assert found is not None
    assert found.seconds == pytest.approx(4, abs=0.02)
    # One tap right before the music is kept too.
    found = edge_silence(
        _zeros(4) + _flat(0.05, -20) + _zeros(0.7) + _flat(20, _MUSIC), level_db=-60
    )
    assert found is not None and found.seconds == pytest.approx(4, abs=0.02)


def test_slow_ticks_belong_to_the_song() -> None:
    ticks = (_zeros(1.5) + _flat(0.03, -25)) * 5
    found = edge_silence(ticks + _zeros(1.5) + _flat(20, _MUSIC), level_db=-60)
    assert found is not None and found.seconds == pytest.approx(1.5, abs=0.02)


def test_a_silent_stretch_and_an_immediate_start_have_no_edge_silence() -> None:
    assert edge_silence(_zeros(30), level_db=-60) is None
    assert edge_silence(_flat(30, -97), level_db=-60) is None
    assert edge_silence(_flat(30, _MUSIC), level_db=-60) is None
    assert edge_silence([], level_db=-60) is None


def test_levels_around_the_edge_and_the_pauses_inside() -> None:
    levels = _flat(6, -20) + _zeros(0.4) + _flat(5, -15) + _zeros(0.1) + _flat(5, -15)
    assert sound_at_edge(levels) > -21
    assert sound_at_edge(_zeros(1) + levels) == DIGITAL_ZERO_DB
    assert song_level(levels) == pytest.approx(-15, abs=1)
    assert song_level(_zeros(3)) is None
    pauses = quiet_pauses(levels, level_db=-60, minimum_seconds=0.15)
    assert pauses == ((pytest.approx(6.0), pytest.approx(6.4)),)
    assert quiet_pauses(levels, level_db=-60, minimum_seconds=0.15, after_seconds=8) == ()
    # Silence at the edge itself is not a pause inside the song.
    assert quiet_pauses(_zeros(2) + _flat(5, -15), level_db=-60, minimum_seconds=0.15) == ()
