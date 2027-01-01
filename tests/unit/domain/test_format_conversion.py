from __future__ import annotations

from dataclasses import replace

import pytest

from beatneat.domain.format_conversion import (
    CONVERSION_IO_ERROR,
    ConversionOptions,
    ConversionPlanningError,
    ConversionSourceAudio,
    ConversionTarget,
    Mp3Preset,
    conversion_error,
    plan_conversion_audio,
    plan_saved_audio,
)


@pytest.mark.parametrize(
    ("target", "suffix", "lossless"),
    [
        (ConversionTarget.FLAC, ".flac", True),
        (ConversionTarget.ALAC, ".m4a", True),
        (ConversionTarget.WAV, ".wav", True),
        (ConversionTarget.AIFF, ".aiff", True),
        (ConversionTarget.MP3, ".mp3", False),
        (ConversionTarget.AAC, ".m4a", False),
        (ConversionTarget.OPUS, ".opus", False),
        (ConversionTarget.OGG_VORBIS, ".ogg", False),
    ],
)
def test_target_presets_at_an_unchanged_sample_rate(target, suffix, lossless):
    source = ConversionSourceAudio(sample_rate_hz=48_000, channels=2, sample_bits=16, lossless=True)
    plan = plan_conversion_audio(source, ConversionOptions(target))

    assert plan.target.suffix == suffix
    assert plan.target.lossless is lossless
    assert plan.sample_rate_hz == 48_000
    assert plan.channels == 2
    assert plan.dither is False
    assert plan.verification == ("identical_pcm" if lossless else "duration_and_fingerprint")
    assert plan.warning is None


def test_cap_above_source_keeps_the_source_and_does_not_enable_dither():
    source = ConversionSourceAudio(44_100, 2, 16, True)
    plan = plan_conversion_audio(
        source,
        ConversionOptions(ConversionTarget.FLAC, sample_rate_cap_hz=48_000, sample_bits_cap=24),
    )

    assert plan.sample_rate_hz == 44_100
    assert plan.pcm_sample_bits == 16
    assert plan.verification == "identical_pcm"
    assert plan.dither is False


def test_mp3_caps_choose_a_supported_rate_below_source_and_cap():
    source = ConversionSourceAudio(96_000, 2, 24, True)
    plan = plan_conversion_audio(
        source,
        ConversionOptions(
            ConversionTarget.MP3,
            mp3_preset=Mp3Preset.V0,
            sample_rate_cap_hz=45_000,
            sample_bits_cap=16,
        ),
    )

    assert plan.sample_rate_hz == 44_100
    assert plan.pcm_sample_bits == 16
    assert plan.dither
    assert plan.mp3_preset == Mp3Preset.V0


@pytest.mark.parametrize(
    ("rate", "options"),
    [
        (4_000, ConversionOptions(ConversionTarget.MP3, sample_rate_cap_hz=4_000)),
        (96_000, ConversionOptions(ConversionTarget.MP3)),
        (22_050, ConversionOptions(ConversionTarget.MP3, mp3_preset=Mp3Preset.CBR_320)),
    ],
)
def test_mp3_refuses_a_rate_it_cannot_encode_without_violating_the_choice(rate, options):
    source = ConversionSourceAudio(rate, 2, 16, True)
    with pytest.raises(ConversionPlanningError, match="sample rate"):
        plan_conversion_audio(source, options)


def test_lossy_to_lossy_warns_and_lossy_to_lossless_labels_the_larger_copy():
    source = ConversionSourceAudio(44_100, 2, None, False)
    lossy = plan_conversion_audio(source, ConversionOptions(ConversionTarget.AAC, bitrate_kbps=192))
    lossless = plan_conversion_audio(source, ConversionOptions(ConversionTarget.FLAC))

    assert lossy.warning is not None and "quality is lost" in lossy.warning
    assert lossy.bitrate_kbps == 192
    assert lossy.verification == "duration_and_fingerprint"
    assert lossless.warning == "Same audio, bigger file."
    assert lossless.verification == "identical_transformed_pcm"


@pytest.mark.parametrize(
    "options",
    [
        ConversionOptions(ConversionTarget.FLAC, quality=8.5),
        ConversionOptions(ConversionTarget.FLAC, quality=True),
        ConversionOptions(ConversionTarget.AAC, bitrate_kbps=192, quality=2),
        ConversionOptions(ConversionTarget.AAC, quality=float("nan")),
        ConversionOptions(ConversionTarget.OPUS, bitrate_kbps=1),
        ConversionOptions(ConversionTarget.AIFF, quality=2),
        ConversionOptions(ConversionTarget.WAV, sample_rate_cap_hz=True),
        ConversionOptions(ConversionTarget.AIFF, sample_bits_cap=12),
    ],
)
def test_bad_encoder_options_are_rejected_before_building_a_command(options):
    with pytest.raises(ConversionPlanningError):
        plan_conversion_audio(ConversionSourceAudio(48_000, 2, 16, True), options)


def test_mp3_never_discards_channels_to_fit_the_codec():
    source = ConversionSourceAudio(48_000, 6, 16, True)
    with pytest.raises(ConversionPlanningError, match="channels"):
        plan_conversion_audio(source, ConversionOptions(ConversionTarget.MP3))


def test_explicit_cap_applies_to_container_depth_as_well_as_signal():
    source = ConversionSourceAudio(44_100, 2, 8, True)

    plan = plan_conversion_audio(source, ConversionOptions(ConversionTarget.FLAC))
    assert (plan.pcm_sample_bits, plan.encoded_sample_bits) == (8, 16)
    assert plan.verification == "identical_pcm"

    with pytest.raises(ConversionPlanningError, match="8-bit cap"):
        plan_conversion_audio(source, ConversionOptions(ConversionTarget.FLAC, sample_bits_cap=8))


def test_lossless_caps_bind_the_exact_transformed_pcm_reference():
    source = ConversionSourceAudio(96_000, 2, 24, True)
    plan = plan_conversion_audio(
        source,
        ConversionOptions(ConversionTarget.ALAC, sample_rate_cap_hz=44_100, sample_bits_cap=16),
    )

    assert plan.sample_rate_hz == 44_100
    assert plan.decoded_sample_rate_hz == 44_100
    assert plan.source_sample_rate_hz == 96_000
    assert plan.pcm_sample_bits == 16
    assert plan.dither
    assert plan.verification == "identical_transformed_pcm"
    assert "16-bit/44.1 kHz version" in plan.verification_description


@pytest.mark.parametrize(
    ("source_rate", "cap", "rate"),
    [
        (44_100, None, 48_000),
        (48_000, None, 48_000),
        (96_000, None, 48_000),
        (32_000, None, 48_000),
        (22_050, None, 24_000),
        (8_000, None, 8_000),
        (96_000, 44_100, 24_000),
        (48_000, 32_000, 24_000),
        (48_000, 24_000, 24_000),
    ],
)
def test_opus_keeps_treble_unless_a_cap_prevents_it(source_rate, cap, rate):
    """Opus has no 44.1 kHz. With the next lower rate, 24 kHz, a CD song lost all above 12 kHz."""

    source = ConversionSourceAudio(source_rate, 2, None, False)
    plan = plan_conversion_audio(
        source, ConversionOptions(ConversionTarget.OPUS, sample_rate_cap_hz=cap, bitrate_kbps=96)
    )

    assert plan.sample_rate_hz == rate
    assert plan.decoded_sample_rate_hz == 48_000
    assert plan.bitrate_kbps == 96
    assert plan.verification == "duration_and_fingerprint"
    assert "48 kHz" in plan.playback_note


def test_a_lossless_file_from_a_lossy_song_has_the_chosen_bits_and_no_more():
    song = ConversionSourceAudio(44_100, 2, None, False)
    flac = ConversionOptions(ConversionTarget.FLAC)
    assert plan_saved_audio(song, flac).encoded_sample_bits == 16
    assert plan_saved_audio(song, flac, lossy_source_bits=24).encoded_sample_bits == 24
    capped = replace(flac, sample_bits_cap=16)
    assert plan_saved_audio(song, capped, lossy_source_bits=24).encoded_sample_bits == 16
    # A lossless song and a lossy file are planned as in Format conversion.
    fine = ConversionSourceAudio(96_000, 2, 24, True)
    assert plan_saved_audio(fine, flac) == plan_conversion_audio(fine, flac)
    mp3 = ConversionOptions(ConversionTarget.MP3)
    assert plan_saved_audio(song, mp3) == plan_conversion_audio(song, mp3)


def test_mono_or_stereo_lets_a_surround_song_into_a_format_for_two_channels():
    surround = ConversionSourceAudio(48_000, 6, 16, True)
    mp3 = ConversionOptions(ConversionTarget.MP3)
    with pytest.raises(ConversionPlanningError, match=r"has 6\. Add “Mono or stereo”"):
        plan_saved_audio(surround, mp3)
    assert plan_saved_audio(surround, mp3, channels=2).channels == 2
    assert (
        plan_saved_audio(ConversionSourceAudio(48_000, 1, 16, True), mp3, channels=2).channels == 1
    )


@pytest.mark.parametrize("preset", [None, Mp3Preset.V0, Mp3Preset.CBR_320])
@pytest.mark.parametrize(
    ("rate", "made"),
    [(48_000, 48_000), (88_200, 44_100), (96_000, 48_000), (176_400, 44_100), (192_000, 48_000)],
)
def test_a_song_finer_than_an_mp3_gets_the_highest_rate_that_fits_it(preset, rate, made):
    mp3 = ConversionOptions(ConversionTarget.MP3, mp3_preset=preset)
    song = ConversionSourceAudio(rate, 2, 24, True)
    assert plan_saved_audio(song, mp3).sample_rate_hz == made
    # What the person chose as the highest rate stays, and a lossless file keeps its rate.
    assert plan_saved_audio(song, replace(mp3, sample_rate_cap_hz=32_000)).sample_rate_hz == 32_000
    assert plan_saved_audio(song, ConversionOptions(ConversionTarget.FLAC)).sample_rate_hz == rate


def test_a_song_finer_than_an_aac_file_gets_half_its_rate():
    aac = ConversionOptions(ConversionTarget.AAC)
    for rate, made in ((96_000, 96_000), (176_400, 88_200), (192_000, 96_000), (384_000, 96_000)):
        song = ConversionSourceAudio(rate, 2, 24, True)
        assert plan_saved_audio(song, aac).sample_rate_hz == made


def test_only_a_lossless_file_takes_a_higher_sample_rate_and_never_a_lower_one_by_that():
    song = ConversionSourceAudio(44_100, 2, 16, True)
    flac = ConversionOptions(ConversionTarget.FLAC)
    plan = plan_saved_audio(song, flac, raise_rate_to_hz=96_000)
    assert (plan.sample_rate_hz, plan.decoded_sample_rate_hz) == (96_000, 96_000)
    assert plan.verification == "identical_transformed_pcm"
    finer = replace(song, sample_rate_hz=192_000)
    assert plan_saved_audio(finer, flac, raise_rate_to_hz=96_000).sample_rate_hz == 192_000
    with pytest.raises(ConversionPlanningError, match="higher sample rate"):
        plan_saved_audio(song, ConversionOptions(ConversionTarget.MP3), raise_rate_to_hz=96_000)


@pytest.mark.parametrize(
    ("lossless", "target", "caps", "loss", "note"),
    [
        (True, ConversionTarget.FLAC, {}, "", "The new file holds the same sound."),
        (True, ConversionTarget.MP3, {}, "lossy", "MP3 is lossy, so quality is lost for good."),
        (
            True,
            ConversionTarget.FLAC,
            {"sample_bits_cap": 16, "sample_rate_cap_hz": 48_000},
            "reduced",
            "The sound is reduced to 16-bit/48 kHz for good.",
        ),
        (False, ConversionTarget.FLAC, {}, "", "Same audio, bigger file."),
        (
            False,
            ConversionTarget.OPUS,
            {},
            "lossy_again",
            "The file is lossy already. Converting it again loses more quality for good.",
        ),
    ],
)
def test_what_the_new_file_lacks_for_good_is_said(lossless, target, caps, loss, note):
    source = ConversionSourceAudio(
        96_000 if lossless else 44_100, 2, 24 if lossless else None, lossless
    )
    if target is ConversionTarget.MP3:
        caps = {"sample_rate_cap_hz": 48_000}
    plan = plan_conversion_audio(source, ConversionOptions(target, **caps))

    assert plan.quality_loss == loss
    assert plan.quality_note == note


@pytest.mark.parametrize(("channels", "asked", "taken"), [(1, 320, 256), (2, 510, 510)])
def test_opus_takes_no_more_bits_than_its_channels_can_have(channels, asked, taken):
    source = ConversionSourceAudio(48_000, channels, 16, True)
    options = ConversionOptions(ConversionTarget.OPUS, bitrate_kbps=asked)
    assert plan_conversion_audio(source, options).bitrate_kbps == taken


@pytest.mark.parametrize(
    "error",
    [
        "[WinError 5] Access is denied: 'C:\\\\Music\\\\One.flac'",
        "[WinError 32] The process cannot access the file: 'C:\\\\a.wav' -> 'C:\\\\b\\\\.a.wav'",
        '[Errno 13] Permission denied: "/music/It\'s one.flac"',
        "[Errno 28] No space left on device",
    ],
)
def test_only_the_technical_part_of_a_waiting_row_gets_plain_words(error: str) -> None:
    """The row also says where the original is. That sentence was lost with the technical part."""

    where = (
        'The original is in recovery at "C:\\Recovery\\.convert-7f\\One.wav". Start BeatNeat again.'
    )
    assert conversion_error(error) == CONVERSION_IO_ERROR
    assert conversion_error(f"{error} {where}") == f"{CONVERSION_IO_ERROR} {where}"
    assert conversion_error(f"Undo did not finish. {error} {where}") == (
        f"Undo did not finish. {CONVERSION_IO_ERROR} {where}"
    )


def test_an_error_of_the_system_or_with_a_hidden_name_gets_plain_words() -> None:
    assert conversion_error(PermissionError(13, "Permission denied")) == CONVERSION_IO_ERROR
    assert conversion_error("could not open .convert-7f/One.flac") == CONVERSION_IO_ERROR
    assert conversion_error("The song has no sound.") == "The song has no sound."
