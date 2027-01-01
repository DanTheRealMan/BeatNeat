"""Independent checks with made-up samples. No installed audio tools needed."""

from dataclasses import replace

import pytest

from beatneat.audio.format_conversion_codec import conversion_source_audio, encoder_options
from beatneat.audio.format_conversion_verification import (
    ConversionVerificationError,
    require_target_shape,
)
from beatneat.audio.lossless_codec import _stream_facts
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionPlanningError,
    plan_conversion_audio,
)
from beatneat.domain.format_conversion import ConversionTarget as Target


def _source(layout, channels):
    return conversion_source_audio(
        _stream_facts(
            {
                "streams": [
                    {
                        "codec_name": "pcm_s16le",
                        "sample_fmt": "s16",
                        "channels": channels,
                        "sample_rate": "48000",
                        "channel_layout": layout,
                        "bits_per_sample": 16,
                    }
                ]
            }
        )
    )


@pytest.mark.parametrize(("layout", "channels"), [("5.0", 5), ("6.1", 7), ("7.1", 8)])
def test_opus_speaker_order(layout, channels):
    plan = plan_conversion_audio(_source(layout, channels), ConversionOptions(Target.OPUS))
    args = encoder_options(plan)
    assert args[args.index("-mapping_family") + 1] == "1"
    assert plan.channel_layout == layout


@pytest.mark.parametrize(("channels", "layout"), [(1, "mono"), (2, "stereo")])
def test_workshop_verifies_the_requested_mix(channels, layout):
    from beatneat.domain.format_conversion import plan_saved_audio

    plan = plan_saved_audio(_source("5.1", 6), ConversionOptions(Target.WAV), channels=channels)
    probe = _stream_facts(
        {
            "streams": [
                {
                    "codec_name": "pcm_s16le",
                    "channels": channels,
                    "sample_rate": 48000,
                    "channel_layout": layout,
                    "bits_per_sample": 16,
                }
            ],
            "format": {"format_name": "wav"},
        }
    )
    require_target_shape(plan, probe)
    assert plan.channel_layout == layout


def test_same_number_of_speakers_is_not_enough():
    plan = plan_conversion_audio(_source("5.1(side)", 6), ConversionOptions(Target.WAV))
    probe = _stream_facts(
        {
            "streams": [
                {
                    "codec_name": "pcm_s16le",
                    "channels": 6,
                    "sample_rate": 48000,
                    "channel_layout": "5.1",
                    "bits_per_sample": 16,
                }
            ],
            "format": {"format_name": "wav"},
        }
    )
    with pytest.raises(ConversionVerificationError, match="speaker"):
        require_target_shape(plan, probe)
    require_target_shape(plan, replace(probe, channel_layout="5.1(side)"))


@pytest.mark.parametrize(
    ("layout", "channels", "target"),
    [
        ("7.1(wide)", 8, Target.AAC),
        ("5.1(side)", 6, Target.OPUS),
        ("7.1", 8, Target.ALAC),
        ("5.1", 6, Target.AIFF),
        ("5.0(side)", 5, Target.OGG_VORBIS),
    ],
)
def test_unavailable_layout_is_held_in_plan(layout, channels, target):
    with pytest.raises(ConversionPlanningError, match="speaker"):
        plan_conversion_audio(_source(layout, channels), ConversionOptions(target))


def test_peak_is_independent_of_packet_end_and_original_rate():
    from beatneat.audio.loudness import R128Meter
    from beatneat.audio.quality_analysis import _Run

    meter = R128Meter(True)
    command = " ".join(meter.output(1))
    assert command.index("ebur128") < command.index("asetrate=48000") < command.index("apad")
    assert "aresample=192000" in command
    run = _Run(returncode=0)
    run.tail = ["Peak level dB: -1.000000", "Peak level dB: -2.000000"]
    assert meter.result(run).peak == pytest.approx(10 ** (-1 / 20))
    run.tail.reverse()
    assert meter.result(run).peak == pytest.approx(10 ** (-1 / 20))


def test_float_overflow_is_held_before_encoding(tmp_path, monkeypatch):
    import struct

    from beatneat.audio import format_conversion_codec as codec
    from beatneat.domain.format_conversion import ConversionSourceAudio

    source = tmp_path / "Song.opus"

    def read(*args, listener, **kwargs):
        listener(struct.pack("<4f", 0.0, 0.0, 0.0, -1.001))

    monkeypatch.setattr(codec, "read_song", read)
    checker = codec.FormatConversionCodec(codec=None, fingerprints=None)
    monkeypatch.setattr(checker, "_ffmpeg", lambda: "unused")
    recipe = codec.conversion_encoding(
        source,
        tmp_path / ".new.flac",
        ConversionSourceAudio(48000, 2, None, False),
        ConversionOptions(Target.FLAC),
    )
    with pytest.raises(ConversionVerificationError, match="clip"):
        checker._read_song(source, recipe, None)
    checker._read_song(source, replace(recipe, gain_db=-3), None)


def test_a_steady_or_short_fingerprint_proves_nothing(monkeypatch):
    from types import SimpleNamespace

    from beatneat.audio import format_conversion_verification as verify

    items = {"steady": (1,) * 100, "short": range(12), "cut": range(100), "good": range(200)}
    monkeypatch.setattr(
        verify, "decompress_fingerprint", lambda name: SimpleNamespace(items=tuple(items[name]))
    )
    assert [name for name in items if verify.says_enough(name, 25)] == ["good"]
    assert not verify.says_enough(None, 25)


@pytest.mark.parametrize("channels", [9, 32, 64])
def test_other_unlabelled_aiff_counts_can_still_reach_the_full_check(channels):
    plan = plan_conversion_audio(_source(None, channels), ConversionOptions(Target.AIFF))
    assert plan.channels == channels


@pytest.mark.parametrize("target", [Target.MP3, Target.OPUS, Target.ALAC, Target.AAC])
@pytest.mark.parametrize(
    ("source", "count", "ordinary"), [("BL+BR", 2, "stereo"), ("FL", 1, "mono")]
)
def test_output_proof_agrees_with_encoder_for_one_or_two_nonstandard_channels(
    target, source, count, ordinary
):
    from dataclasses import replace

    from beatneat.audio.sound_filters import usual_names

    song = replace(_source(source, count), speakers=tuple(source.split("+")))
    plan = plan_conversion_audio(song, ConversionOptions(target))
    assert f"channel_layout={ordinary}" in usual_names(target, song.speakers)
    assert plan.channel_layout == ordinary
    assert plan_conversion_audio(song, ConversionOptions(Target.WAV)).channel_layout == source
