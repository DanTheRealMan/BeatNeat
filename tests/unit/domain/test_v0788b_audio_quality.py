"""0.7.88 part B: the detailed duplicate-quality model (domain/audio_quality) and its ranking.

The requirement: the duplicates choice weighs the quality of lossy and lossless
copies: the lossless bit rate, VBR over CBR, the lossy bit rate, the audio level, MP3 file errors
and other measures. These tests build profiles by hand (no file, no decoder) and check each
detector, the elimination with its tie bands, the reasons, the album aggregation and that the
basic model is the 0.7.87 ranking.
"""

from __future__ import annotations

import random
from dataclasses import replace

import pytest

from beatneat.domain import audio_quality as aq
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules

DETAILED = aq.QualitySettings()
PRIORITY = (r"M:\Music\Main Library", "*", r"M:\Music\Device Copies")


def _decoded(**values: object) -> aq.DecodedFacts:
    base: dict[str, object] = {
        "seconds": 200.0,
        "cutoff_hz": 19_600.0,
        "cutoff_sharpness_db": 45.0,
        "dynamic_range_db": 9.0,
        "loudness_lufs": -10.0,
        "effective_bits": 16,
    }
    base.update(values)
    return aq.DecodedFacts(**base)  # type: ignore[arg-type]


def _facts(
    path: str,
    *,
    lossless: bool = False,
    kbps: float | None = 320,
    mode: str | None = "cbr",
    codec: str | None = None,
    encoder: str | None = "LAME 3.99.5",
    preset: str | None = None,
    decoded: aq.DecodedFacts | None = None,
    integrity: str = "pass",
    bits: int | None = None,
    rate: int = 44_100,
    channels: int = 2,
    md5: bool | None = None,
    drm: bool = False,
    lowpass: float | None = None,
    profile: bool = True,
    duration: float = 200.0,
    ber: float | None = None,
) -> rules.CopyFacts:
    header = aq.HeaderFacts(
        codec=codec or ("flac" if lossless else "mp3"),
        lossless=lossless,
        drm=drm,
        bitrate_kbps=kbps,
        bitrate_mode=None if lossless else mode,
        sample_rate=rate,
        channels=channels,
        bits_per_sample=bits if lossless else None,
        encoder=encoder,
        encoder_settings=preset,
        lowpass_hz=lowpass,
        md5_present=md5,
        duration_seconds=duration,
    )
    quality = (
        aq.QualityProfile(
            header=header,
            decoded=decoded,
            status="analysed" if decoded is not None else "header_only",
        )
        if profile
        else None
    )
    return rules.CopyFacts(
        path=path,
        lossless=lossless,
        bitrate=None if kbps is None else int(kbps * 1000),
        integrity=integrity,
        tag_status="none",
        sample_rate=rate,
        channels=channels,
        quality=quality,
        duration=duration,
        fingerprint_ber=ber,
    )


def _rank(
    copies: list[rules.CopyFacts],
    settings: aq.QualitySettings = DETAILED,
    *,
    per_format_class: bool = True,
) -> list[rules.RankedCopy]:
    return list(
        rules.rank_copies(
            copies, priority=PRIORITY, per_format_class=per_format_class, quality=settings
        )
    )


def _kept(ranked: list[rules.RankedCopy]) -> list[str]:
    return [entry.facts.path for entry in ranked if entry.kept]


# -- detectors --------------------------------------------------------------------------------


def test_a_lossless_file_with_an_encoders_lowpass_is_a_transcode() -> None:
    header = aq.HeaderFacts(codec="flac", lossless=True, sample_rate=44_100, bits_per_sample=16)
    fake = aq.transcode_assessment(
        header, _decoded(cutoff_hz=16_050.0, cutoff_sharpness_db=60.0), "balanced"
    )
    assert fake is not None and fake.suspected and fake.implied_kbps == 128
    assert fake.phrase(True) == "ends at about 16.1 kHz (an old recording or a converted MP3)"
    real = aq.transcode_assessment(
        header, _decoded(cutoff_hz=22_050.0, cutoff_sharpness_db=3.0), "balanced"
    )
    assert real is not None and not real.suspected and real.phrase(True) == "no transcode signs"
    # A mastering lowpass at 20.6 kHz is no transcode at the balanced sensitivity (production's
    # Thomas Dolby FLAC of the calibration sample), but the aggressive one would flag it.
    mastered = _decoded(cutoff_hz=19_300.0, cutoff_sharpness_db=37.0)
    assert not aq.transcode_assessment(header, mastered, "balanced").suspected  # type: ignore[union-attr]
    assert aq.transcode_assessment(header, mastered, "aggressive").suspected  # type: ignore[union-attr]
    # A gradual roll-off (an old recording) is never a transcode.
    soft = _decoded(cutoff_hz=12_000.0, cutoff_sharpness_db=8.0)
    assert not aq.transcode_assessment(header, soft, "aggressive").suspected  # type: ignore[union-attr]
    assert aq.transcode_assessment(header, mastered, "off") is None
    assert aq.transcode_assessment(header, None, "balanced") is None


def test_a_320_kbps_mp3_cut_at_16_khz_is_an_upconverted_128() -> None:
    header = aq.HeaderFacts(codec="mp3", bitrate_kbps=320, bitrate_mode="cbr", sample_rate=44_100)
    found = aq.transcode_assessment(
        header, _decoded(cutoff_hz=16_000.0, cutoff_sharpness_db=55.0), "balanced"
    )
    assert found is not None and found.suspected and found.implied_kbps == 128
    honest = aq.HeaderFacts(codec="mp3", bitrate_kbps=128, bitrate_mode="cbr", sample_rate=44_100)
    assert not aq.transcode_assessment(  # type: ignore[union-attr]
        honest, _decoded(cutoff_hz=16_000.0, cutoff_sharpness_db=55.0), "balanced"
    ).suspected
    # The LAME tag's own lowpass is the expectation when it names one.
    lame = replace(header, encoder="LAME 3.99.5", lowpass_hz=20_500.0)
    assert aq.transcode_assessment(  # type: ignore[union-attr]
        lame, _decoded(cutoff_hz=18_300.0, cutoff_sharpness_db=50.0), "balanced"
    ).suspected


def test_upsampled_hi_res_padded_bit_depth_and_mono_in_stereo() -> None:
    hires = aq.HeaderFacts(codec="flac", lossless=True, sample_rate=96_000, bits_per_sample=24)
    upsampled = _decoded(cutoff_hz=21_800.0, cutoff_sharpness_db=40.0, above_22k_db=-95.0)
    assert aq.effective_sample_rate(hires, upsampled) == 44_100
    from_dat = _decoded(cutoff_hz=23_500.0, cutoff_sharpness_db=40.0, above_22k_db=-85.0)
    assert aq.effective_sample_rate(hires, from_dat) == 48_000
    real = _decoded(cutoff_hz=40_000.0, cutoff_sharpness_db=5.0, above_22k_db=-30.0)
    assert aq.effective_sample_rate(hires, real) == 96_000
    assert aq.effective_bits(hires, _decoded(effective_bits=16)) == 16
    assert aq.effective_bits(hires, None) == 24
    stereo = aq.HeaderFacts(codec="mp3", channels=2)
    assert aq.effective_channels(stereo, _decoded(stereo_side_db=-150.0)) == 1
    assert aq.effective_channels(stereo, _decoded(stereo_side_db=-12.0)) == 2


def test_encoder_tiers_codec_equivalence_and_the_vbr_credit() -> None:
    v0 = aq.HeaderFacts(codec="mp3", encoder="LAME 3.99.5", encoder_settings="-V 0")
    assert aq.encoder_tier(v0) == 3
    assert aq.encoder_tier(replace(v0, encoder_settings="-b 128", bitrate_kbps=128)) == 2
    assert aq.encoder_tier(replace(v0, encoder="LAME 3.80", encoder_settings=None)) == 0
    assert aq.encoder_tier(aq.HeaderFacts(codec="mp3")) == 1
    assert aq.encoder_tier(aq.HeaderFacts(codec="aac", encoder="FAAC 1.28")) == 0
    assert aq.encoder_tier(aq.HeaderFacts(codec="aac", encoder="iTunes 12.1")) == 2
    vbr = aq.HeaderFacts(codec="mp3", bitrate_kbps=245, bitrate_mode="vbr")
    assert aq.equivalent_kbps(vbr, DETAILED, None) == pytest.approx(306.2, abs=0.1)
    assert aq.equivalent_kbps(vbr, replace(DETAILED, vbr_preference="tie_only"), None) == 245
    aac = aq.HeaderFacts(codec="aac", bitrate_kbps=128, bitrate_mode="cbr")
    assert aq.equivalent_kbps(aac, DETAILED, None) == pytest.approx(166.4)
    capped = aq.Transcode(True, 16_000.0, 20_000.0, True, implied_kbps=128)
    cbr = aq.HeaderFacts(codec="mp3", bitrate_kbps=320, bitrate_mode="cbr")
    assert aq.equivalent_kbps(cbr, DETAILED, capped) == 128


def test_settings_validation() -> None:
    assert aq.validate_factors(["Level", "bitrate"]) == ("level", "bitrate")
    with pytest.raises(ValueError, match="Unknown quality factor"):
        aq.validate_factors(["loudness"])
    with pytest.raises(ValueError, match="twice"):
        aq.validate_factors(["level", "level"])
    assert aq.validate_codec_equivalence({"aac": 140})["aac"] == 140
    with pytest.raises(ValueError, match="25-400"):
        aq.validate_codec_equivalence({"opus": 900})
    with pytest.raises(ValueError, match="Unknown lossy codec"):
        aq.validate_codec_equivalence({"flac": 100})


def test_profiles_round_trip_through_their_documents() -> None:
    profile = aq.QualityProfile(
        header=aq.HeaderFacts(codec="mp3", bitrate_kbps=192.0, bitrate_mode="vbr"),
        decoded=_decoded(spectrum_db=(-5.0, -7.5), decode_warnings=12, error_messages=("x",)),
        status="analysed",
        analysis_seconds=1.2,
    )
    again = aq.QualityProfile.from_document(profile.document())
    assert again == profile
    assert aq.QualityProfile.from_document({"status": "bogus", "header": {}}).status == "failed"


# -- the quality preferences ------------------------------------------------------------------


def test_lame_v0_vbr_beats_cbr_256_and_ties_cbr_320_which_vbr_then_wins() -> None:
    clean = _decoded()
    v0 = _facts(r"M:\Music\Unfiled\a\v0.mp3", kbps=245, mode="vbr", preset="-V 0", decoded=clean)
    cbr256 = _facts(r"M:\Music\Main Library\a\256.mp3", kbps=256, decoded=clean)
    ranked = _rank([cbr256, v0])
    assert _kept(ranked) == [v0.path]
    assert ranked[1].decided_by == "bitrate"
    cbr320 = _facts(r"M:\Music\Main Library\a\320.mp3", kbps=320, decoded=clean)
    ranked = _rank([cbr320, v0])
    assert _kept(ranked) == [v0.path]
    assert ranked[1].decided_by == "encoding"
    assert "VBR encoding" in str(ranked[1].quality_reason)
    v2 = _facts(r"M:\Music\Unfiled\a\v2.mp3", kbps=190, mode="vbr", preset="-V 2", decoded=clean)
    assert _kept(_rank([cbr320, v2])) == [cbr320.path]
    # tie_only: VBR wins a bit rate tie only (320 is more than 10 % above 245).
    assert _kept(_rank([cbr320, v0], replace(DETAILED, vbr_preference="tie_only"))) == [cbr320.path]


def test_decoder_errors_and_integrity_lose_before_the_bit_rate() -> None:
    v0 = _facts(
        r"M:\Music\Unfiled\a\v0.mp3", kbps=245, mode="vbr", preset="-V 0", decoded=_decoded()
    )
    broken = _facts(
        r"M:\Music\Main Library\a\256.mp3", kbps=256, decoded=_decoded(decode_errors=30)
    )
    ranked = _rank([broken, v0])
    assert _kept(ranked) == [v0.path]
    assert ranked[1].decided_by == "integrity"
    sentence = rules.kept_because(ranked)
    assert sentence.startswith("Kept MP3 LAME 3.99.5 -V 0 VBR 245 kbps")
    assert "removed MP3 LAME 3.99.5 CBR 256 kbps" in sentence
    assert "30 decoder error(s)" in sentence
    damaged = _facts(r"M:\Music\Main Library\a\320.mp3", kbps=320, integrity="damaged")
    plain = _facts(r"M:\Music\Unfiled\a\128.mp3", kbps=128)
    assert _kept(_rank([damaged, plain])) == [plain.path]
    # A high bit rate cannot prove that two errors were only junk after the song.
    junk = _facts(r"M:\Music\Main Library\a\x.mp3", kbps=320, decoded=_decoded(decode_errors=2))
    lower = _facts(r"M:\Music\Unfiled\a\y.mp3", kbps=192, decoded=_decoded())
    assert _kept(_rank([lower, junk])) == [lower.path]
    # An old encoder's thousands of overreads lose to a clean copy of the same rate.
    sloppy = _facts(
        r"M:\Music\Main Library\a\s.mp3", kbps=192, decoded=_decoded(decode_warnings=2600)
    )
    tidy = _facts(r"M:\Music\Unfiled\a\t.mp3", kbps=192, decoded=_decoded())
    assert _kept(_rank([sloppy, tidy])) == [tidy.path]


def test_a_true_flac_beats_one_transcoded_from_lossy_and_both_classes_are_kept() -> None:
    fake = _facts(
        r"M:\Music\Main Library\a\fake.flac",
        lossless=True,
        kbps=820,
        bits=16,
        md5=True,
        decoded=_decoded(cutoff_hz=16_000.0, cutoff_sharpness_db=60.0),
    )
    real = _facts(
        r"M:\Music\Unfiled\a\real.flac",
        lossless=True,
        kbps=900,
        bits=16,
        md5=True,
        decoded=_decoded(cutoff_hz=22_050.0, cutoff_sharpness_db=4.0),
    )
    mp3 = _facts(r"M:\Music\Main Library\a\x.mp3", kbps=320, decoded=_decoded())
    ranked = _rank([fake, mp3, real])
    assert _kept(ranked) == [real.path, mp3.path]
    removed = next(entry for entry in ranked if not entry.kept)
    assert removed.facts.path == fake.path and removed.decided_by == "authenticity"
    assert removed.successor == real.path
    because = rules.kept_because(ranked)
    assert "ends at about 16 kHz (an old recording or a converted MP3)" in because
    assert because.startswith("Kept FLAC 16/44.1 kHz, no transcode signs")


def test_drm_protected_copies_are_never_the_best() -> None:
    protected = _facts(
        r"M:\Music\Main Library\a\x.m4p",
        kbps=256,
        codec="aac",
        encoder="iTunes",
        decoded=_decoded(),
    )
    mp3 = _facts(r"M:\Music\Device Copies\a\x.mp3", kbps=128, decoded=_decoded())
    ranked = _rank([protected, mp3])
    assert _kept(ranked) == [mp3.path]
    assert ranked[1].decided_by == "drm"
    # Even the only lossless copy is not kept as its class's best when it is protected.
    alac = _facts(
        r"M:\Music\Main Library\a\y.m4a", lossless=True, codec="alac", kbps=900, bits=16, drm=True
    )
    assert _kept(_rank([alac, mp3])) == [mp3.path]


def test_level_decides_only_beyond_its_margins() -> None:
    loud = _decoded(clipped_runs=1_800, dynamic_range_db=5.6, loudness_lufs=-5.8)
    gentle = _decoded(clipped_runs=0, dynamic_range_db=11.1, loudness_lufs=-17.8)
    remaster = _facts(r"M:\Music\Main Library\a\r.mp3", kbps=320, decoded=loud)
    original = _facts(r"M:\Music\Device Copies\a\o.mp3", kbps=320, decoded=gentle)
    ranked = _rank([remaster, original])
    assert _kept(ranked) == [original.path]
    assert ranked[1].decided_by == "level"
    # Tiny differences tie: the location priority decides (Main Library first).
    a = _facts(
        r"M:\Music\Main Library\a\a.mp3",
        decoded=_decoded(loudness_lufs=-10.4, dynamic_range_db=9.1),
    )
    b = _facts(
        r"M:\Music\Device Copies\a\b.mp3",
        decoded=_decoded(loudness_lufs=-9.8, dynamic_range_db=10.9),
    )
    ranked = _rank([b, a])
    assert _kept(ranked) == [a.path] and ranked[1].decided_by == "location"
    assert "audio ranks equal" in rules.kept_because(ranked)
    # A copy far quieter than its group is a bad rip.
    quiet = _facts(r"M:\Music\Main Library\a\q.mp3", decoded=_decoded(loudness_lufs=-31.0))
    normal = _facts(r"M:\Music\Device Copies\a\n.mp3", decoded=_decoded(loudness_lufs=-11.0))
    third = _facts(r"M:\Music\Unfiled\a\t.mp3", decoded=_decoded(loudness_lufs=-12.0))
    ranked = _rank([quiet, normal, third])
    assert quiet.path not in _kept(ranked)


def test_completeness_cut_off_dropouts_and_missing_audio() -> None:
    truncated = _facts(r"M:\Music\Main Library\a\t.mp3", decoded=_decoded(truncated_seconds=40.0))
    whole = _facts(r"M:\Music\Device Copies\a\w.mp3", kbps=256, decoded=_decoded())
    assert _kept(_rank([truncated, whole])) == [whole.path]
    skipping = _facts(r"M:\Music\Main Library\a\s.mp3", decoded=_decoded(dropouts=3))
    assert _kept(_rank([skipping, whole])) == [whole.path]
    cut = _facts(
        r"M:\Music\Main Library\a\c.mp3", duration=198.0, decoded=_decoded(abrupt_end=True)
    )
    full = _facts(r"M:\Music\Device Copies\a\f.mp3", duration=199.8, decoded=_decoded())
    ranked = _rank([cut, full])
    assert _kept(ranked) == [full.path] and ranked[1].decided_by == "completeness"


def test_a_decoded_measure_decides_only_when_every_copy_has_it() -> None:
    clipped = _facts(r"M:\Music\Main Library\a\c.mp3", decoded=_decoded(clipped_runs=4_000))
    unknown = _facts(r"M:\Music\Device Copies\a\u.mp3")
    # No decoded profile for one copy: the level is skipped and the location decides.
    ranked = _rank([unknown, clipped])
    assert _kept(ranked) == [clipped.path] and ranked[1].decided_by == "location"
    # Neither the profile's header nor its decode: the encoder tier is skipped too.
    plain_a = _facts(r"M:\Music\Main Library\a\a.mp3", profile=False)
    plain_b = _facts(r"M:\Music\Device Copies\a\b.mp3", encoder=None)
    assert _kept(_rank([plain_b, plain_a])) == [plain_a.path]


def test_the_factor_order_and_subset_are_settings() -> None:
    errors = _facts(r"M:\Music\Main Library\a\e.mp3", kbps=320, decoded=_decoded(decode_errors=50))
    low = _facts(r"M:\Music\Unfiled\a\l.mp3", kbps=128, decoded=_decoded())
    assert _kept(_rank([errors, low])) == [low.path]
    bitrate_first = replace(DETAILED, factors=("bitrate", "integrity"))
    assert _kept(_rank([errors, low], bitrate_first)) == [low.path]
    nothing = replace(DETAILED, factors=())
    ranked = _rank([low, errors], nothing)
    assert _kept(ranked) == [low.path] and ranked[1].decided_by == "integrity"
    # Without playback damage the selected factors still decide.
    clean = replace(errors, quality=replace(errors.quality, decoded=_decoded()))
    assert _kept(_rank([clean, low], bitrate_first)) == [clean.path]
    assert _rank([clean, low], nothing)[1].decided_by == "location"


def test_fingerprint_agreement_breaks_a_quality_tie() -> None:
    near = _facts(r"M:\Music\Unfiled\a\n.mp3", decoded=_decoded(), ber=0.02)
    far = _facts(r"M:\Music\Main Library\a\f.mp3", decoded=_decoded(), ber=0.12)
    ranked = _rank([far, near])
    assert _kept(ranked) == [near.path] and ranked[1].decided_by == "fingerprint"
    close = _facts(r"M:\Music\Main Library\a\c.mp3", decoded=_decoded(), ber=0.04)
    assert _kept(_rank([close, near])) == [close.path]


def test_the_lossless_bit_rate_is_a_weak_signal_only() -> None:
    small = _facts(r"M:\Music\Main Library\a\s.flac", lossless=True, kbps=600, bits=16, md5=True)
    large = _facts(r"M:\Music\Unfiled\a\l.flac", lossless=True, kbps=1_000, bits=16, md5=True)
    ranked = _rank([large, small])
    assert _kept(ranked) == [small.path] and ranked[1].decided_by == "location"
    silence = _facts(r"M:\Music\Main Library\a\z.flac", lossless=True, kbps=150, bits=16, md5=True)
    assert _kept(_rank([silence, large])) == [large.path]
    hires = _facts(
        r"M:\Music\Unfiled\a\h.flac",
        lossless=True,
        kbps=2_400,
        bits=24,
        md5=True,
        rate=96_000,
        decoded=_decoded(
            cutoff_hz=40_000.0, cutoff_sharpness_db=4.0, above_22k_db=-30.0, effective_bits=24
        ),
    )
    cd = _facts(
        r"M:\Music\Main Library\a\c.flac",
        lossless=True,
        kbps=900,
        bits=16,
        md5=True,
        decoded=_decoded(cutoff_hz=22_050.0, cutoff_sharpness_db=3.0),
    )
    ranked = _rank([cd, hires])
    assert _kept(ranked) == [hires.path] and ranked[1].decided_by == "resolution"
    # A 24-bit/88.2 kHz file of 16-bit CD audio (upsampled, padded) is a CD's audio in a bigger
    # file: it never beats the CD copy, whatever the location says (0.9.9; before, a tie).
    fake_hires = _facts(
        r"M:\Music\Unfiled\a\f.flac",
        lossless=True,
        kbps=2_200,
        bits=24,
        md5=True,
        rate=88_200,
        decoded=_decoded(
            cutoff_hz=21_000.0, cutoff_sharpness_db=40.0, above_22k_db=-100.0, effective_bits=16
        ),
    )
    ranked = _rank([fake_hires, cd])
    assert _kept(ranked) == [cd.path] and ranked[1].decided_by == "resolution"


def test_the_basic_model_is_the_0787_ranking() -> None:
    generator = random.Random(88)
    basic = replace(DETAILED, model="basic")
    for _round in range(200):
        copies = [
            _facts(
                rf"M:\Music\{folder}\x{index}.mp3",
                lossless=generator.random() < 0.2,
                kbps=generator.choice([128, 192, 256, 320]),
                integrity=generator.choice(["pass", "attention", "fail", "not_checked"]),
                decoded=_decoded(decode_errors=generator.choice([0, 50])),
            )
            for index, folder in enumerate(
                generator.sample(["Main Library", "Unfiled", "Device Copies", "Other"], 3)
            )
        ]
        old = rules.rank_copies(copies, priority=PRIORITY, per_format_class=True)
        new = rules.rank_copies(copies, priority=PRIORITY, per_format_class=True, quality=basic)
        assert [(entry.facts.path, entry.kept, entry.decided_by) for entry in old] == [
            (entry.facts.path, entry.kept, entry.decided_by) for entry in new
        ]
        assert all(entry.quality_summary is None for entry in new)


def test_deciding_criterion_and_detailed_best_follow_the_model() -> None:
    v0 = _facts(r"M:\Music\Unfiled\a\v0.mp3", kbps=245, mode="vbr", decoded=_decoded())
    cbr = _facts(r"M:\Music\Main Library\a\c.mp3", kbps=192, decoded=_decoded())
    assert rules.deciding_criterion(v0, cbr, priority=PRIORITY, quality=DETAILED) == "bitrate"
    assert rules.detailed_best([cbr, v0], quality=DETAILED, priority=PRIORITY) is v0
    assert rules.criterion_label("encoding").startswith("a better encoding")
    assert rules.criterion_label("level.clipping") == "no clipping"


# -- albums ----------------------------------------------------------------------------------


def _album(folder: str, tracks: int, **options: object) -> albums.AlbumFacts:
    copies = [
        _facts(rf"{folder}\{number:02d} Song {number}.mp3", **options)  # type: ignore[arg-type]
        for number in range(1, tracks + 1)
    ]
    unit = albums.AlbumUnit(
        unit_id=albums.unit_id(folder, ("album", "artist")),
        folder=folder,
        album="Album",
        album_artist="Artist",
        discs=((1, tracks),),
        paths=tuple(copy.path for copy in copies),
        positions={albums.path_key(copy.path): (1, index + 1) for index, copy in enumerate(copies)},
    )
    return albums.AlbumFacts(unit=unit, copies=tuple(copies))


def test_albums_compare_their_tracks_profiles_with_share_bands() -> None:
    vbr = _album(r"M:\Music\Unfiled\Artist\Album", 10, kbps=245, mode="vbr", decoded=_decoded())
    cbr = _album(r"M:\Music\Main Library\Artist\Album", 10, kbps=192, decoded=_decoded())
    ranking = albums.rank_albums([cbr, vbr], priority=PRIORITY, quality=DETAILED)
    assert ranking.order[0] == vbr.unit.unit_id
    assert ranking.deciding(vbr.unit.unit_id, cbr.unit.unit_id) == "bitrate"
    assert ranking.summaries[vbr.unit.unit_id]["vbr_share"] == 1.0
    assert albums.album_criterion_label("bitrate").startswith("a higher mean effective bit rate")
    # One damaged track of ten never sends the better album away (the 0.7.66 rule then keeps
    # both): the shares of intact tracks, 0.9 and 1.0, are within the 25 % band.
    better = _album(r"M:\Music\Unfiled\X\Album", 10, kbps=320, decoded=_decoded())
    worse = _album(r"M:\Music\Main Library\X\Album", 10, kbps=128, decoded=_decoded())
    flawed = list(better.copies)
    flawed[2] = replace(flawed[2], integrity="fail")
    better = albums.AlbumFacts(unit=better.unit, copies=tuple(flawed))
    ranking = albums.rank_albums([worse, better], priority=PRIORITY, quality=DETAILED)
    assert ranking.order[0] == better.unit.unit_id
    # Half the album damaged does.
    for index in range(5):
        flawed[index] = replace(flawed[index], integrity="damaged")
    better = albums.AlbumFacts(unit=better.unit, copies=tuple(flawed))
    ranking = albums.rank_albums([worse, better], priority=PRIORITY, quality=DETAILED)
    assert ranking.order[0] == worse.unit.unit_id
    assert ranking.deciding(worse.unit.unit_id, better.unit.unit_id) == "integrity"
