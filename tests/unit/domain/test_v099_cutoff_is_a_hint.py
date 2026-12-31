"""An audio cutoff is a hint, never proof: every kind of copy at every cutoff.

An old recording, a sampler or an FM tape ends at 4, 8 or 11 kHz, exactly like a decoded MP3. So
only BeatNeat's own conversion journal takes a lossless file out of its class.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from itertools import permutations
from typing import Any

import pytest

from beatneat.domain import audio_quality as aq
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules

FULL = 21_800.0
CUTOFFS = (4_000.0, 8_000.0, 11_000.0, 15_000.0, 16_000.0, FULL)
SETTINGS = [
    aq.QualitySettings(model=model, transcode_sensitivity=sensitivity)  # type: ignore[arg-type]
    for model in ("detailed", "basic")
    for sensitivity in (*aq.TRANSCODE_MARGINS_HZ, "off")
]
LOSSY = ("mp3_128", "mp3_256", "mp3_320", "aac_256", "mp3_brightened")
MADE = ("made_from_mp3_128", "made_from_mp3_320", "made_from_aac_256")
LOSSLESS = ("same_again", "noisier", "studio_24_96")


def _copy(kind: str, cutoff: float, *, folder: str = "") -> rules.CopyFacts:
    """One kind of copy of a recording that ends at ``cutoff``. The genuine FLAC file has the
    longest path, so it loses every tie."""

    lossless = kind not in LOSSY
    suffix = "m4a" if kind == "aac_256" else "flac" if lossless else "mp3"
    folder = folder or ("Genuine Compact Disc Rips" if kind == "genuine" else kind)
    band, sharpness, bits, rate, kbps = cutoff, 45.0, 16, 44_100, 900
    origin = None
    if cutoff == FULL:
        sharpness = 0.4
    if kind == "noisier":
        band, sharpness = cutoff - 20.0, 12.0
    elif kind == "same_again":
        band = cutoff + 60.0
    elif kind == "studio_24_96":
        bits, rate, band = 24, 96_000, 38_000.0 if cutoff == FULL else cutoff
    elif kind in LOSSY:
        kbps = {"mp3_128": 128, "mp3_256": 256, "aac_256": 256}.get(kind, 320)
        # A brightened file, and the encoder's own noise, reach the encoder's lowpass.
        band = 20_100.0 if kind == "mp3_brightened" else min(cutoff, 20_100.0)
        band, sharpness = (min(band, 16_400.0) if kbps == 128 else band), 45.0
    elif kind in MADE:
        codec, source = kind.removeprefix("made_from_").split("_")
        band = min(cutoff, 16_400.0 if source == "128" else 20_100.0)
        origin = aq.LossyOrigin(codec=codec, bitrate_kbps=float(source))
    profile = aq.QualityProfile(
        aq.HeaderFacts(
            codec={"m4a": "aac"}.get(suffix, suffix),
            lossless=lossless,
            sample_rate=rate,
            channels=2,
            bits_per_sample=bits if lossless else None,
            bitrate_kbps=float(kbps),
            bitrate_mode=None if lossless else "cbr",
        ),
        aq.DecodedFacts(
            seconds=200.0,
            decoded_seconds=200.0,
            rms_dbfs=-18.0,
            cutoff_hz=band,
            cutoff_sharpness_db=sharpness,
            above_22k_db=-60.0 if band > 24_000 else -120.0,
            effective_bits=bits if lossless else None,
        ),
        status="analysed",
    )
    return rules.CopyFacts(
        path=f"C:/Music/{folder}/Low Tide.{suffix}",
        lossless=lossless,
        bitrate=kbps * 1000,
        integrity="pass",
        tag_status="none",
        sample_rate=rate,
        channels=2,
        quality=profile,
        duration=200.0,
        origin=origin,
    )


def _name(settings: aq.QualitySettings) -> str:
    return f"{settings.model}-{settings.transcode_sensitivity}"


every_setting = pytest.mark.parametrize("quality", SETTINGS, ids=_name)
every_cutoff = pytest.mark.parametrize("cutoff", CUTOFFS, ids=lambda hz: f"{hz / 1000:g}kHz")
every_keep = pytest.mark.parametrize("classes", [False, True], ids=["single", "classes"])


def _rankings(
    copies: Sequence[rules.CopyFacts], quality: aq.QualitySettings, classes: bool
) -> list[tuple[rules.RankedCopy, ...]]:
    return [
        rules.rank_copies(given, quality=quality, order=order, per_format_class=classes)
        for given in permutations(copies)
        for order in rules.QUALITY_ORDERS
    ]


@every_keep
@every_cutoff
@every_setting
@pytest.mark.parametrize("kind", [*LOSSY, *MADE])
def test_no_cutoff_puts_a_genuine_lossless_file_behind_a_lossy_one(
    kind: str, cutoff: float, quality: aq.QualitySettings, classes: bool
) -> None:
    genuine, other = _copy("genuine", cutoff), _copy(kind, cutoff)
    for ranked in _rankings([genuine, other], quality, classes):
        first, second = ranked
        assert first.facts.path == genuine.path and first.kept
        assert first.facts.lossless and first.facts.origin is None
        assert not second.facts.lossless
        # The best copy of each kind: both stay, as before 0.9.9.
        assert second.kept is classes


@every_keep
@every_cutoff
@every_setting
@pytest.mark.parametrize("kind", LOSSLESS)
def test_the_recordings_own_band_decides_nothing_between_lossless_copies(
    kind: str, cutoff: float, quality: aq.QualitySettings, classes: bool
) -> None:
    genuine, other = _copy("genuine", cutoff), _copy(kind, cutoff)
    for ranked in _rankings([genuine, other], quality, classes):
        assert [entry.kept for entry in ranked] == [True, False]
        assert all(entry.facts.lossless for entry in ranked)
        assert {entry.decided_by for entry in ranked}.isdisjoint({"authenticity", "origin"})
        if kind == "studio_24_96" and quality.detailed:
            # A 24/96 transfer of an old recording never loses to its CD copy for the cutoff.
            assert ranked[0].facts.path == other.path


@every_cutoff
@pytest.mark.parametrize("sensitivity", ["balanced", "off"])
def test_a_copy_that_really_has_more_beats_a_cut_one(cutoff: float, sensitivity: Any) -> None:
    quality = aq.QualitySettings(transcode_sensitivity=sensitivity)
    full = _copy("genuine", FULL)
    cut = _copy("same_again", cutoff, folder="A")
    decides = cutoff != FULL and sensitivity != "off"
    for ranked in _rankings([full, cut], quality, False):
        assert (ranked[0].facts.path == full.path) is decides
        assert (ranked[1].decided_by == "authenticity") is decides
    # A third copy with the same early end changes nothing between the two.
    third = _copy("noisier", cutoff, folder="A folder with a very much longer name")
    place = {
        entry.facts.path: entry.rank
        for entry in rules.rank_copies([full, cut, third], quality=quality)
    }
    assert (place[full.path] < place[cut.path]) is decides


@every_keep
@every_cutoff
@every_setting
def test_every_kind_together_keeps_a_genuine_lossless_copy(
    cutoff: float, quality: aq.QualitySettings, classes: bool
) -> None:
    kinds = ["genuine", *LOSSLESS, *MADE, *LOSSY]
    copies = [_copy(kind, cutoff) for kind in kinds]
    genuine = {copy.path for copy in copies if copy.lossless and copy.origin is None}
    for given in (copies, copies[::-1]):
        ranked = rules.rank_copies(given, quality=quality, per_format_class=classes)
        kept = {entry.facts.path for entry in ranked if entry.kept}
        assert len(kept & genuine) == 1 and len(kept) == 1 + classes
        for entry in ranked:
            if entry.facts.path in genuine - kept:
                assert entry.successor in genuine


def _album(folder: str, copies: Sequence[rules.CopyFacts]) -> albums.AlbumFacts:
    tracks = [
        replace(copy, path=f"{folder}/0{track} Song{copy.path[copy.path.rindex('.') :]}")
        for track, copy in enumerate(copies, start=1)
    ]
    unit = albums.AlbumUnit(
        unit_id=folder,
        folder=folder,
        album="Breakwater",
        album_artist="The Harbor Lamps",
        discs=((1, len(tracks)),),
        paths=tuple(copy.path for copy in tracks),
        positions={
            albums.path_key(copy.path): (1, track) for track, copy in enumerate(tracks, start=1)
        },
    )
    return albums.AlbumFacts(unit, tuple(tracks))


def _album_of(kind: str) -> Callable[[str], albums.AlbumFacts]:
    return lambda folder: _album(folder, [_copy(kind, cutoff) for cutoff in CUTOFFS])


@every_setting
@pytest.mark.parametrize("kind", [*LOSSY, *MADE, *LOSSLESS])
def test_whole_albums_follow_the_same_rule(kind: str, quality: aq.QualitySettings) -> None:
    genuine = _album_of("genuine")("C:/Music/A genuine album in a longer folder")
    other = _album_of(kind)("C:/A")
    for given in permutations([genuine, other]):
        for order in rules.QUALITY_ORDERS:
            ranking = albums.rank_albums(given, quality=quality, order=order)
            first = ranking.order[0]
            why = ranking.deciding(*ranking.order)
            if kind in LOSSLESS:
                assert why not in {"authenticity", "origin", "lossless_share"}
                if kind == "studio_24_96" and quality.detailed:
                    assert first == other.unit.unit_id
            else:
                assert (first, why) == (genuine.unit.unit_id, "lossless_share")
            assert ranking.summaries[genuine.unit.unit_id]["lossless_share"] == 1.0


@pytest.mark.parametrize("cutoff", CUTOFFS[:-1])
def test_a_whole_album_that_really_has_more_beats_a_cut_one(cutoff: float) -> None:
    quality = aq.QualitySettings()
    full = _album("C:/Music/A longer folder", [_copy("genuine", FULL)] * 6)
    cut = _album("C:/A", [_copy("same_again", cutoff)] * 6)
    for given in permutations([full, cut]):
        ranking = albums.rank_albums(given, quality=quality)
        assert ranking.order[0] == full.unit.unit_id
        assert ranking.deciding(*ranking.order) == "authenticity"


def test_the_whole_album_that_reaches_higher_stays_before_the_path_decides() -> None:
    higher = _album("C:/Music/A longer folder", [_copy("genuine", 16_500.0)] * 5)
    lower = _album("C:/A", [_copy("genuine", 16_100.0)] * 5)
    near = _album("C:/A", [_copy("genuine", 16_410.0)] * 5)
    header_only = aq.QualityProfile(lower.copies[0].quality.header)  # type: ignore[union-attr]
    unknown = _album("C:/A", [replace(copy, quality=header_only) for copy in lower.copies])
    lossy = [_album(folder, [_copy("mp3_320", FULL)] * 5) for folder in ("C:/Longer", "C:/A")]
    off = aq.QualitySettings(transcode_sensitivity="off")
    for first, second, quality, winner, why in (
        (higher, lower, aq.QualitySettings(), higher, "reach"),
        (higher, near, aq.QualitySettings(), near, "path"),
        (higher, unknown, aq.QualitySettings(), unknown, "path"),
        (higher, lower, off, lower, "path"),
        (lossy[0], lossy[1], aq.QualitySettings(), lossy[1], "path"),
    ):
        for given in permutations([first, second]):
            ranking = albums.rank_albums(given, quality=quality)
            assert ranking.order[0] == winner.unit.unit_id
            assert ranking.deciding(*ranking.order) == why
    # The same words as for one copy, so both are translated together.
    assert albums.album_criterion_label("reach") == rules.criterion_label("reach")


@pytest.mark.parametrize("classes", [False, True])
@pytest.mark.parametrize("order", rules.QUALITY_ORDERS)
def test_basic_compares_a_made_file_by_its_sources_bit_rate(
    order: rules.QualityOrder, classes: bool
) -> None:
    """Also when the caller already counts it as lossy and passes the FLAC file's own rate."""

    basic = aq.QualitySettings(model="basic")
    made = _copy("made_from_mp3_128", FULL, folder="A")
    real = _copy("mp3_320", FULL, folder="A much longer folder")
    for given in (made, replace(made, lossless=False)):
        assert rules.ranked_as(given).bitrate == 128_000
        for copies in permutations([given, real]):
            ranked = rules.rank_copies(copies, quality=basic, order=order, per_format_class=classes)
            assert [entry.facts.path for entry in ranked if entry.kept] == [real.path]
            assert ranked[1].decided_by == "bitrate"


def test_a_repairable_copy_wins_only_when_it_really_has_more() -> None:
    quality = aq.QualitySettings()
    clean = _copy("genuine", 8_000.0)
    for cutoff, wins in ((8_000.0, False), (FULL, True)):
        noisy = replace(_copy("noisier", cutoff, folder="A"), integrity="repairable")
        for copies in permutations([clean, noisy]):
            ranked = rules.rank_copies(copies, quality=quality)
            assert (ranked[0].facts.path == noisy.path) is wins


# -- two lossy copies, one of them a file BeatNeat made ------------------------------------------

BETTER = [
    ("mp3_256", "made_from_mp3_128"),
    ("mp3_320", "made_from_mp3_128"),
    ("aac_256", "made_from_mp3_128"),
    ("made_from_mp3_320", "mp3_128"),
    ("made_from_aac_256", "mp3_128"),
]


@every_keep
@pytest.mark.parametrize("cutoff", [8_000.0, 15_000.0, FULL], ids=["8kHz", "15kHz", "full"])
@pytest.mark.parametrize(("better", "worse"), BETTER, ids=lambda kind: kind)
def test_a_cutoff_alone_never_sends_the_higher_known_bit_rate_away(
    better: str, worse: str, cutoff: float, classes: bool
) -> None:
    """The recording's own early end caps the rate of one copy only: it stops far below the band
    of its 320 kbps, and just below the band of 128 kbps."""

    for quality in (aq.QualitySettings(), aq.QualitySettings(model="basic")):
        for folders in (("A", "A much longer folder"), ("A much longer folder", "A")):
            good, poor = _copy(better, cutoff, folder=folders[0]), _copy(worse, cutoff)
            poor = replace(poor, path=poor.path.replace(f"/{worse}/", f"/{folders[1]}/"))
            for ranked in _rankings([good, poor], quality, classes):
                assert len([entry for entry in ranked if entry.kept]) == 1
                kept, removed = ranked[0].facts, ranked[1].facts
                held = rules.unproven_replacement(kept, removed, quality=quality)
                wrong = kept.path == poor.path
                assert held == ("kept_copy_origin_unclear" if wrong else None)
                assert not (wrong and cutoff == FULL)


def test_a_file_that_may_come_from_a_low_rate_waits_beside_a_better_lossy_copy() -> None:
    """Changed by another program since its conversion, so its origin is only possible."""

    quality = aq.QualitySettings()
    changed = replace(_copy("made_from_mp3_128", 15_000.0), origin=None)
    origin = _copy("made_from_mp3_128", 15_000.0).origin
    for real, held in (("mp3_320", "kept_copy_origin_unclear"), ("mp3_128", None)):
        copies = [changed, _copy(real, 15_000.0)]
        kept, removed = (it.facts for it in rules.rank_copies(copies, quality=quality))
        assert kept.lossless and not removed.lossless
        code = rules.unproven_replacement(kept, removed, quality=quality, possible_origin=origin)
        # Between equal rates the original file wins over the made one.
        assert code == (held or "kept_copy_origin_unclear")


@pytest.mark.parametrize("cutoffs", [(16_500.0, 16_100.0), (21_800.0, 21_400.0)])
def test_the_copy_that_reaches_higher_stays_before_the_path_decides(
    cutoffs: tuple[float, float],
) -> None:
    higher = _copy("genuine", cutoffs[0], folder="A much longer folder")
    lower = _copy("genuine", cutoffs[1], folder="A")
    ranked = _rankings([higher, lower], aq.QualitySettings(), False)
    for entries in ranked:
        assert [entry.facts.path for entry in entries] == [higher.path, lower.path]
        assert entries[1].decided_by == "reach"
        # It ranks after every quality factor, so a past removal isn't swapped back for it.
        assert "reach" in rules.TIE_BREAK_CRITERIA
        assert rules.kept_because(entries) == (
            "This copy has audio that reaches a higher frequency."
        )
        (round_,) = rules.ranking_evidence(entries, quality=aq.QualitySettings())
        (step,) = [step for step in round_.steps if step.id == "reach"]
        assert (step.state, step.values) == (
            "decides",
            tuple(f"{hz / 1000:.1f} kHz" for hz in cutoffs),
        )

    # Any other step decides first; a difference nobody can see, a copy never analysed and
    # cutoffs switched off leave it to the path.
    reviewed = replace(lower, tag_status="verified")
    near = replace(_copy("genuine", cutoffs[0] - 90.0), path=lower.path)
    unknown = replace(lower, quality=aq.QualityProfile(lower.quality.header))  # type: ignore[union-attr]
    for other, quality, step_id in (
        (reviewed, aq.QualitySettings(), "tags"),
        (near, aq.QualitySettings(), "path"),
        (unknown, aq.QualitySettings(), "path"),
        (lower, aq.QualitySettings(transcode_sensitivity="off"), "path"),
        (lower, aq.QualitySettings(model="basic"), "path"),
    ):
        for entries in _rankings([higher, other], quality, False):
            assert entries[0].facts.path == other.path
            assert entries[1].decided_by == step_id
            shown = rules.ranking_evidence(entries, quality=quality)[0].steps
            assert "reach" not in {step.id for step in shown}
