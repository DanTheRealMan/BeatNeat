"""Files made from a lossy one, padded files and claimed resolutions in the duplicate ranking."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from itertools import permutations

import pytest

from beatneat.domain import audio_quality as aq
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules
from beatneat.domain.lossy_origin import assess_origin, early_end, resolution_is_real

DETAILED = aq.QualitySettings()
BASIC = aq.QualitySettings(model="basic")
MODES = [(quality, keep) for quality in (DETAILED, BASIC) for keep in (False, True)]
MODE_IDS = ["detailed-single", "detailed-classes", "basic-single", "basic-classes"]

REAL_LOSSLESS = ("cd", "hires")
MADE = ("flac_from_mp3_128", "flac_from_mp3_320", "flac_from_aac_256")
LOSSY = ("mp3_320", "aac_256")


def _measured(
    codec: str, *, bits: int | None, rate: int, cutoff: float, used: int | None = None
) -> aq.QualityProfile:
    lossless = bits is not None
    return aq.QualityProfile(
        aq.HeaderFacts(
            codec=codec,
            lossless=lossless,
            sample_rate=rate,
            channels=2,
            bits_per_sample=bits,
        ),
        aq.DecodedFacts(
            seconds=200.0,
            decoded_seconds=200.0,
            rms_dbfs=-18.0,
            cutoff_hz=cutoff,
            cutoff_sharpness_db=45.0,
            above_22k_db=-60.0 if cutoff > 24_000 else -120.0,
            effective_bits=used or bits,
        ),
        status="analysed",
    )


def _lossless(
    name: str,
    bits: int,
    rate: int,
    cutoff: float,
    *,
    analysed: bool,
    used: int | None = None,
    origin: aq.LossyOrigin | None = None,
) -> rules.CopyFacts:
    profile = _measured("flac", bits=bits, rate=rate, cutoff=cutoff, used=used)
    if not analysed:
        profile = aq.QualityProfile(profile.header)
    return rules.CopyFacts(
        path=f"C:/Music/{name}/Low Tide.flac",
        lossless=True,
        bitrate=900_000,
        integrity="pass",
        tag_status="none",
        sample_rate=rate,
        channels=2,
        quality=profile,
        duration=200.0,
        origin=origin,
    )


def _lossy(name: str, codec: str, kbps: int, *, analysed: bool) -> rules.CopyFacts:
    suffix = {"mp3": "mp3", "aac": "m4a"}[codec]
    profile = _measured(codec, bits=None, rate=44_100, cutoff=20_000.0)
    if not analysed:
        profile = aq.QualityProfile(profile.header)
    return rules.CopyFacts(
        path=f"C:/Music/{name}/Low Tide.{suffix}",
        lossless=False,
        bitrate=kbps * 1000,
        integrity="pass",
        tag_status="none",
        sample_rate=44_100,
        channels=2,
        quality=profile,
        duration=200.0,
    )


def _copy(kind: str, *, analysed: bool, name: str | None = None) -> rules.CopyFacts:
    """One kind of copy; the made and padded ones sit in the shorter folder, which wins ties."""

    folder = name or {"cd": "Compact Disc Rips", "hires": "Studio Masters"}.get(kind, kind[-3:])
    if kind == "cd":
        return _lossless(folder, 16, 44_100, 21_800.0, analysed=analysed)
    if kind == "hires":
        return _lossless(folder, 24, 96_000, 38_000.0, analysed=analysed)
    if kind == "padded":
        return _lossless(folder, 24, 44_100, 21_800.0, analysed=analysed, used=16)
    if kind.startswith("flac_from"):
        codec, kbps = kind.removeprefix("flac_from_").split("_")
        cutoff = {"128": 16_000.0, "320": 20_000.0, "256": 21_800.0}[kbps]
        origin = aq.LossyOrigin(codec=codec, bitrate_kbps=float(kbps))
        return _lossless(folder, 24, 44_100, cutoff, analysed=analysed, origin=origin)
    codec, kbps = kind.split("_")
    return _lossy(folder, codec, int(kbps), analysed=analysed)


def _kept(ranked: Sequence[rules.RankedCopy]) -> set[str]:
    return {entry.facts.path for entry in ranked if entry.kept}


@pytest.mark.parametrize("analysed", [True, False], ids=["analysed", "headers"])
@pytest.mark.parametrize(("quality", "classes"), MODES, ids=MODE_IDS)
def test_a_file_made_from_a_lossy_one_never_beats_a_real_lossless_copy(
    quality: aq.QualitySettings, classes: bool, analysed: bool
) -> None:
    for real, made in [(real, made) for real in REAL_LOSSLESS for made in MADE]:
        pair = [_copy(real, analysed=analysed), _copy(made, analysed=analysed)]
        for copies in permutations(pair):
            ranked = rules.rank_copies(copies, quality=quality, per_format_class=classes)
            assert ranked[0].facts.path == pair[0].path, (real, made)
            assert not ranked[1].facts.lossless
            # Its class is lossy: it stays only as the best lossy copy.
            assert ranked[1].kept is classes


@pytest.mark.parametrize("analysed", [True, False], ids=["analysed", "headers"])
@pytest.mark.parametrize(("quality", "classes"), MODES, ids=MODE_IDS)
@pytest.mark.parametrize(
    ("made", "lossy"),
    [
        ("flac_from_mp3_128", "mp3_320"),
        ("flac_from_mp3_128", "aac_256"),
        ("flac_from_mp3_320", "mp3_320"),
        ("flac_from_aac_256", "aac_256"),
    ],
)
def test_a_file_made_from_a_lossy_one_never_beats_an_equal_or_better_lossy_copy(
    made: str, lossy: str, quality: aq.QualitySettings, classes: bool, analysed: bool
) -> None:
    pair = [_copy(lossy, analysed=analysed), _copy(made, analysed=analysed)]
    for copies in permutations(pair):
        ranked = rules.rank_copies(copies, quality=quality, per_format_class=classes)
        assert _kept(ranked) == {pair[0].path}
        assert ranked[1].successor == pair[0].path


@pytest.mark.parametrize(("quality", "classes"), MODES, ids=MODE_IDS)
def test_every_kind_together_keeps_the_real_copies(
    quality: aq.QualitySettings, classes: bool
) -> None:
    kinds = ["cd", "hires", "padded", *MADE, *LOSSY]
    copies = [
        _copy(kind, analysed=True, name=f"{index} {kind}") for index, kind in enumerate(kinds)
    ]
    forward = rules.rank_copies(copies, quality=quality, per_format_class=classes)
    backward = rules.rank_copies(copies[::-1], quality=quality, per_format_class=classes)
    assert [entry.facts.path for entry in forward] == [entry.facts.path for entry in backward]
    kept = _kept(forward)
    made = {copy.path for copy in copies if copy.origin is not None}
    assert not kept & made
    assert len(kept) == (2 if classes else 1)
    if quality.detailed:
        assert copies[1].path in kept
    if classes:
        assert kept & {copies[-1].path, copies[-2].path}


@pytest.mark.parametrize(("quality", "classes"), MODES, ids=MODE_IDS)
@pytest.mark.parametrize("integrity", ["pass", "repairable", "fail", "not_checked"])
def test_between_a_file_and_its_own_source_the_source_wins(
    quality: aq.QualitySettings, classes: bool, integrity: str
) -> None:
    source = replace(_copy("mp3_320", analysed=False), integrity=integrity)
    middle = _copy("flac_from_mp3_320", analysed=False)
    made = replace(
        middle, origin=replace(middle.origin, bitrate_kbps=330.0, sources=(source.path,))
    )
    for copies in permutations([source, made]):
        ranked = rules.rank_copies(copies, quality=quality, per_format_class=classes)
        if integrity == "fail":  # 0.9.10: a source that no longer plays loses, and it waits
            assert _kept(ranked) == {made.path}
            assert ranked[1].deciding_stage == "integrity.playback"
            held = rules.unproven_replacement(made, source, quality=quality)
            assert held == "kept_copy_unmeasured"
            continue
        assert _kept(ranked) == {source.path}
        assert ranked[1].decided_by == "origin"
        if quality.detailed:
            assert ranked[1].quality_reason == "this copy was made from the kept copy"


@pytest.mark.parametrize(("quality", "classes"), MODES, ids=MODE_IDS)
def test_a_clear_cutoff_leaves_the_file_lossless_without_a_journal(
    quality: aq.QualitySettings, classes: bool
) -> None:
    measured = replace(_copy("flac_from_mp3_128", analysed=True), origin=None)
    mp3 = _copy("mp3_320", analysed=True)
    for copies in permutations([mp3, measured]):
        ranked = rules.rank_copies(copies, quality=quality, per_format_class=classes)
        assert ranked[0].facts == measured and measured.lossless
        assert _kept(ranked) == ({measured.path, mp3.path} if classes else {measured.path})
        assert rules.origin_sentence(ranked) == ""
    # It may be a converted MP3 all the same: a person decides before another copy goes for it.
    assert rules.unproven_replacement(measured, mp3, quality=quality) == "kept_copy_origin_unclear"
    cd = _copy("cd", analysed=True)
    if quality.detailed:
        for copies in permutations([cd, measured]):
            assert rules.rank_copies(copies, quality=quality)[0].facts.path == cd.path
    assert rules.unproven_replacement(measured, cd, quality=quality) == "kept_copy_origin_unclear"
    assert rules.unproven_replacement(cd, measured, quality=quality) is None


def test_the_reason_names_the_source_in_plain_words() -> None:
    ranked = rules.rank_copies(
        [_copy("flac_from_mp3_320", analysed=False), _copy("cd", analysed=False)], quality=DETAILED
    )
    assert ranked[1].quality_summary == "FLAC made from an MP3 file, 320 kbps"
    assert ranked[1].quality_reason == (
        "the kept copy has real lossless audio (this copy: made from an MP3 file, 320 kbps)"
    )
    assert ranked[1].decided_by == "authenticity"
    basic = rules.rank_copies(
        [_copy("flac_from_aac_256", analysed=False), _copy("cd", analysed=False)], quality=BASIC
    )
    assert rules.kept_because(basic) == (
        "This copy has lossless audio. Low Tide.flac was made from an AAC file, 256 kbps, "
        "so it counts as that file."
    )


def test_the_explanation_shows_the_origin_step() -> None:
    copies = [_copy("flac_from_mp3_320", analysed=False), _copy("cd", analysed=False)]
    ranked = rules.rank_copies(copies, quality=DETAILED)
    (shown,) = rules.ranking_evidence(ranked, quality=DETAILED)
    step = next(step for step in shown.steps if step.state == "decides")
    assert step.id == "authenticity"
    assert set(step.values) == {"real lossless audio", "made from an MP3 file, 320 kbps"}
    for quality in (DETAILED, BASIC):
        ranked = rules.rank_copies(
            [_copy("flac_from_mp3_320", analysed=False), _copy("mp3_320", analysed=False)],
            quality=quality,
        )
        (shown,) = rules.ranking_evidence(ranked, quality=quality)
        (step,) = [step for step in shown.steps if step.state == "decides"]
        assert (step.id, step.label) == ("origin", "Original file")
        assert set(step.values) == {"Original file", "Made from an MP3 file, 320 kbps"}


def test_padded_bits_lose_to_the_genuine_cd_copy_and_claimed_ones_are_held() -> None:
    cd = _copy("cd", analysed=False)
    for copies in permutations([cd, _copy("padded", analysed=True)]):
        ranked = rules.rank_copies(copies, quality=DETAILED)
        assert ranked[0].facts.path == cd.path
        assert ranked[1].deciding_stage == "resolution.padding"
        assert "16-bit/44.1 kHz audio in a 24-bit/44.1 kHz file" in str(ranked[1].quality_reason)
    claimed = _copy("padded", analysed=False)
    ranked = rules.rank_copies([cd, claimed], quality=DETAILED)
    assert ranked[0].facts.path == claimed.path
    assert rules.unproven_resolution(claimed, cd, quality=DETAILED)


def test_a_genuine_high_resolution_copy_wins_once_it_was_measured() -> None:
    cd = _copy("cd", analysed=False)
    genuine = _copy("hires", analysed=True)
    assert rules.rank_copies([cd, genuine], quality=DETAILED)[0].facts.path == genuine.path
    assert not rules.unproven_resolution(genuine, cd, quality=DETAILED)
    assert rules.unproven_resolution(_copy("hires", analysed=False), cd, quality=DETAILED)
    # Nothing is held where the resolution did not decide, or is not compared at all.
    damaged = replace(cd, integrity="fail")
    assert not rules.unproven_resolution(_copy("hires", analysed=False), damaged, quality=DETAILED)
    assert not rules.unproven_resolution(_copy("hires", analysed=False), cd, quality=BASIC)


@pytest.mark.parametrize(
    ("bits", "rate", "cutoff", "used", "real"),
    [
        (24, 44_100, 21_800.0, 24, True),
        (24, 96_000, 30_000.0, 24, True),
        # A decoded MP3 320 stops at 20 kHz; no verdict, so the extra bits prove nothing.
        (24, 44_100, 20_000.0, 24, False),
        # Only a CD's band in a 96 kHz file.
        (24, 96_000, 21_800.0, 24, False),
        (24, 44_100, 16_000.0, 24, False),
    ],
)
def test_what_proves_a_resolution(
    bits: int, rate: int, cutoff: float, used: int, real: bool
) -> None:
    profile = _measured("flac", bits=bits, rate=rate, cutoff=cutoff, used=used)
    assert resolution_is_real(profile, "balanced") is real
    assert not resolution_is_real(aq.QualityProfile(profile.header), "balanced")


def test_an_upsampled_file_with_a_soft_edge_proves_no_resolution() -> None:
    """A soft resampler leaves no sharp cutoff, so there is no verdict; the band still ends."""

    profile = _measured("flac", bits=24, rate=96_000, cutoff=21_800.0, used=24)
    assert profile.decoded is not None
    soft = replace(profile, decoded=replace(profile.decoded, cutoff_sharpness_db=10.0))
    assert assess_origin(soft, "balanced").verdict == "uncertain"
    assert not resolution_is_real(soft, "balanced")


def test_cutoffs_decide_nothing_when_their_setting_is_off() -> None:
    profile = _measured("flac", bits=24, rate=44_100, cutoff=16_000.0)
    assert assess_origin(profile, "balanced").verdict == "probably_lossy_origin"
    assert early_end(profile, DETAILED) is not None
    assert early_end(profile, aq.QualitySettings(transcode_sensitivity="off")) is None
    assert early_end(profile, aq.QualitySettings(factors=("integrity", "bitrate"))) is None


@pytest.mark.parametrize("quality", [DETAILED, BASIC], ids=["detailed", "basic"])
def test_a_whole_album_made_from_a_lossy_one_ranks_as_its_source(
    quality: aq.QualitySettings,
) -> None:
    def album(folder: str, kind: str, sources: Sequence[str] = ()) -> albums.AlbumFacts:
        copies = []
        for track in range(1, 6):
            copy = _copy(kind, analysed=False)
            path = f"{folder}/0{track} Song{copy.path[copy.path.rindex('.') :]}"
            origin = copy.origin
            if origin is not None and sources:
                origin = replace(origin, sources=(sources[track - 1],))
            # The source album's worst track needs a repair, which must not matter.
            state = "repairable" if kind in LOSSY and track == 1 else "pass"
            copies.append(replace(copy, path=path, origin=origin, integrity=state))
        unit = albums.AlbumUnit(
            unit_id=folder,
            folder=folder,
            album="Breakwater",
            album_artist="The Harbor Lamps",
            discs=((1, 5),),
            paths=tuple(copy.path for copy in copies),
            positions={
                albums.path_key(copy.path): (1, track) for track, copy in enumerate(copies, start=1)
            },
        )
        return albums.AlbumFacts(unit, tuple(copies))

    lossy = album("C:/Music/A long folder name", "mp3_320")
    made = album("C:/A", "flac_from_mp3_320", [copy.path for copy in lossy.copies])
    cd = album("C:/Music/A longer folder name still", "cd")
    for order in permutations([lossy, made, cd]):
        ranking = albums.rank_albums(order, quality=quality)
        assert ranking.order == (cd.unit.unit_id, lossy.unit.unit_id, made.unit.unit_id)
        assert ranking.deciding(lossy.unit.unit_id, made.unit.unit_id) == "origin"
        assert ranking.summaries[made.unit.unit_id]["lossless_share"] == 0.0
