"""Faults applied before a hypothetical encoder and its exact reference alike."""

import numpy as np
import pytest

from beatneat.audio.format_conversion_codec import _level, _room, level_fault
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionSourceAudio,
    ConversionTarget,
    plan_conversion_audio,
)

RATE = 48000


def _song(t):
    return np.c_[
        0.22 * np.sin(2 * np.pi * t * (221 + 71 * t)), 0.19 * np.sin(2 * np.pi * t * (777 + 35 * t))
    ]


def _check(x, y, lossless=False):
    plan = plan_conversion_audio(
        ConversionSourceAudio(RATE, 2, 24, True),
        ConversionOptions(
            ConversionTarget.FLAC if lossless else ConversionTarget.MP3, sample_bits_cap=16
        ),
    )

    def scan(audio):
        level = _level(plan, RATE)
        data = (audio * 2**31).astype("<i4").tobytes()
        for i in range(0, len(data), 10237):
            level.feed(data[i : i + 10237])
        return level.finish()

    return level_fault(scan(x), scan(y), _room(plan), bits=16 if lossless else None)


@pytest.mark.parametrize("lossless", [False, True])
@pytest.mark.parametrize(
    "fault", ["silent", "swap", "gap", "click", "gain", "quieter", "speed", "start", "end"]
)
def test_changed_sound(fault, lossless):
    t = np.arange(RATE * 3) / RATE
    x = _song(t)
    y = x.copy()
    if fault == "silent":
        y[:, 1] = 0
    if fault == "swap":
        y = y[:, ::-1]
    if fault == "gap":
        y[RATE + 177 : RATE + 657, 1] = 0
    if fault == "click":
        y[RATE + 175, 0] = 0.999
    if fault == "gain":
        y *= 10**0.05
    if fault == "quieter":
        y *= 10**-0.05
    if fault == "speed":
        y = _song(t * 1.001)
    if fault == "start":
        y = y[960:]
    if fault == "end":
        y = y[:-960]
    assert _check(x, y, lossless)


def test_small_codec_delay():
    x = _song(np.arange(RATE * 2) / RATE)
    assert _check(x, np.pad(x, ((48, 0), (0, 0)))) is None


@pytest.mark.parametrize("lossless", [False, True])
def test_extra_noise_on_music(lossless):
    x = _song(np.arange(RATE * 2) / RATE)
    y = x + np.random.default_rng(13).uniform(-0.05, 0.05, x.shape)
    assert _check(x, y, lossless)


def test_basic_install_compares_every_channel(monkeypatch):
    from beatneat.audio import channel_proof

    monkeypatch.setattr(channel_proof, "_np", None)
    x = _song(np.arange(RATE // 2) / RATE)
    assert not _check(x, x)
    assert _check(x, x[:, ::-1])


def test_common_cut_in_exact_reference_has_wrong_duration():
    from beatneat.audio.decoded_audio import DecodedAudio
    from beatneat.audio.format_conversion_verification import (
        ConversionVerificationError,
        verify_converted_audio,
    )
    from beatneat.audio.lossless_codec import AudioStreamFacts

    plan = plan_conversion_audio(
        ConversionSourceAudio(RATE, 2, 24, True),
        ConversionOptions(ConversionTarget.FLAC, sample_bits_cap=16),
    )
    probe = AudioStreamFacts("flac", "s16", RATE, 2, 16, 1.0, "flac")
    whole = DecodedAudio("f" * 64, "", RATE * 8, 2, 4, RATE, 0, (), 0)
    cut = DecodedAudio("e" * 64, "", (RATE - 960) * 8, 2, 4, RATE, 0, (), 0)
    with pytest.raises(ConversionVerificationError, match="duration"):
        verify_converted_audio(plan, probe, cut, cut, song=whole)


def _tones(t, left, right):
    return 0.5 * np.c_[np.sin(2 * np.pi * left * t), np.sin(2 * np.pi * right * t)]


@pytest.mark.parametrize("basic", [False, True])
@pytest.mark.parametrize("fault", ["none", "swap", "other", "inverted", "silent", "lost", "gain"])
@pytest.mark.parametrize("tones", [(4000, 8000), (4000, 440), (12000, 16000), (3999, 4001)])
def test_pure_tones_keep_their_phase(monkeypatch, tones, fault, basic):
    """An average of 0.25 ms is 0 for 4, 8, 12 and 16 kHz: such songs were all refused."""

    from beatneat.audio import channel_proof

    if basic:
        monkeypatch.setattr(channel_proof, "_np", None)
    t = np.arange(RATE // 2 if basic else RATE * 3) / RATE
    x = _tones(t, *tones)
    y = {
        "none": x + 1e-5 * np.sin(2 * np.pi * 3777 * t)[:, None],
        "swap": x[:, ::-1],
        "other": _tones(t, tones[0] + 20, tones[1]),
        "inverted": x * [1, -1],
        "silent": x * [1, 0],
        "lost": np.c_[x[:, 0], x[:, 0]],
        "gain": x * 0.8,
    }[fault]
    if fault == "lost":
        x = x * [1, 0]  # also a silent speaker that gets sound
        assert _check(x, y)
        x = _tones(t, *tones)
    assert (_check(x, y) is None) == (fault == "none")


@pytest.mark.parametrize(
    ("codec", "channels", "speaker", "power", "good"),
    [
        ("ogg_vorbis", 6, 3, 1.8, True),  # its own way with the bass speaker of 5.1
        ("ogg_vorbis", 6, 3, 2.4, False),
        ("ogg_vorbis", 6, 3, 0.5, False),
        ("ogg_vorbis", 6, 0, 1.8, False),
        ("ogg_vorbis", 8, 3, 1.8, False),
        ("opus", 6, 3, 1.8, False),
        ("aac", 6, 3, 1.8, False),
    ],
)
def test_only_vorbis_may_raise_the_bass_speaker_of_5_1(codec, channels, speaker, power, good):
    from beatneat.audio.channel_proof import ChannelProof, level_fault
    from beatneat.audio.song_level import LOSSY_ROOM

    t = np.arange(RATE * 4) / RATE
    notes = [55 if place == 3 else 200 + 40 * place for place in range(channels)]
    x = np.stack([0.3 * np.sin(2 * np.pi * note * t) for note in notes], axis=1)
    y = x.copy()
    y[:, speaker] *= power**0.5

    def scan(audio):
        proof = ChannelProof(channels, RATE, RATE)
        proof.feed((audio * 2**31).astype("<i4").tobytes())
        return proof

    fault = level_fault(scan(x), scan(y), LOSSY_ROOM, bits=None, codec=codec)
    assert (fault is None) == good


@pytest.mark.parametrize("fault", ["none", "swap", "other", "inverted", "silent", "loud"])
@pytest.mark.parametrize("seconds", [0.1, 0.5, 2.9])
def test_the_waves_decide_for_a_short_song(fault, seconds):
    from beatneat.audio.channel_proof import ChannelProof, same_wave
    from beatneat.audio.song_level import LOSSY_ROOM

    t = np.arange(round(RATE * seconds)) / RATE
    x = _song(t) * ([1, 0] if fault == "loud" else [1, 1])
    y = {
        "none": np.round(x * 200) / 200,
        "swap": x[:, ::-1],
        "other": _song(t + 7),
        "inverted": -x,
        "silent": x * [0, 1],
        "loud": _song(t),
    }[fault]

    def scan(audio):
        proof = ChannelProof(2, RATE, RATE)
        proof.feed((audio * 2**31).astype("<i4").tobytes())
        return proof

    assert same_wave(scan(x), scan(y), LOSSY_ROOM) == (fault == "none")
