"""0.8.36 part DQ: a repairable finding never keeps a clearly worse copy (pure rules, no I/O).

The music-loss audit found 1,764 past removals that kept a clearly lower-quality copy, for example
Brothers Four "Greenfields": the 192 kbps copy was removed for a 128 kbps one because the better
copy had a truncated final frame, which BeatNeat repairs losslessly. Under
``duplicate_copies_repairable_defects`` = ``repair_better_copy`` (the default) a copy whose only
findings are repairable counts as repaired when it is clearly better than every clean copy of its
format class: ``duplicate_copies_repair_bitrate_steps`` steps of the MP3 ladder, or
(``duplicate_copies_repair_over_transcode``) no transcode signs where the clean copies show them.
``prefer_no_repair`` is the 0.8.35 ranking. And a copy of the other format class in a kept album's
folder that is better than its class's album copy is kept too (``class_copy_kept``).
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from beatneat.domain import audio_quality as aq
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules

PRIORITY = (r"M:\Music\Unfiled", r"M:\Music\Main Library", "*", r"M:\Music\Device Copies")
DETAILED = aq.QualitySettings()
REPAIRED_BASIC = aq.QualitySettings(model="basic")
OLD = aq.QualitySettings(repairable_ranking="prefer_no_repair")
BETTER = r"M:\Music\Compilations\Top 100 of 1960\Brothers Four - Greenfields.mp3"
WORSE = r"M:\Music\Main Library\Brothers Four\Billboard Hot 100 Singles 1960\13 Greenfields.mp3"


def _copy(
    path: str,
    *,
    kbps: int,
    integrity: str = "pass",
    mode: str | None = "cbr",
    codec: str = "mp3",
    decoded: aq.DecodedFacts | None = None,
    lossless: bool = False,
) -> rules.CopyFacts:
    header = aq.HeaderFacts(
        codec=codec,
        lossless=lossless,
        bitrate_kbps=float(kbps),
        bitrate_mode=None if lossless else mode,
        sample_rate=44_100,
        channels=2,
        bits_per_sample=16 if lossless else None,
        encoder="LAME 3.99.5" if codec == "mp3" else None,
        duration_seconds=180.0,
    )
    return rules.CopyFacts(
        path=path,
        lossless=lossless,
        bitrate=kbps * 1000,
        integrity=integrity,
        tag_status="none",
        sample_rate=44_100,
        channels=2,
        quality=aq.QualityProfile(
            header=header,
            decoded=decoded,
            status="analysed" if decoded is not None else "header_only",
        ),
        duration=180.0,
    )


def _rank(
    copies: list[rules.CopyFacts],
    quality: aq.QualitySettings = DETAILED,
    *,
    order: rules.QualityOrder = "lossless_bitrate_integrity",
) -> dict[str, rules.RankedCopy]:
    ranked = rules.rank_copies(
        copies, order=order, priority=PRIORITY, per_format_class=True, quality=quality
    )
    return {entry.facts.path: entry for entry in ranked}


def test_the_settings_default_to_repairing_the_better_copy() -> None:
    assert aq.QualitySettings().repairable_ranking == "repair_better_copy"
    assert aq.QualitySettings().repair_bitrate_steps == 1
    assert aq.QualitySettings().repair_over_transcode is True
    assert aq.REPAIRABLE_RANKINGS == ("repair_better_copy", "prefer_no_repair")
    document = aq.QualitySettings().document()
    assert document["repairable_ranking"] == "repair_better_copy"
    assert document["repair_bitrate_steps"] == 1


@pytest.mark.parametrize(
    ("kbps", "step"),
    [
        (128, 8),
        (127.9, 8),
        (160, 9),
        (191.5, 10),
        (192, 10),
        (245, 11),
        (256, 12),
        (320, 13),
        (20, -1),
    ],
)
def test_the_bitrate_ladder_places_a_rate_on_its_step(kbps: float, step: int) -> None:
    assert aq.ladder_step(kbps) == step


def test_greenfields_the_better_copy_with_a_truncated_frame_is_kept_and_repaired() -> None:
    copies = [_copy(BETTER, kbps=192, integrity="repairable"), _copy(WORSE, kbps=128)]

    by_path = _rank(copies)

    assert by_path[BETTER].kept and by_path[BETTER].repair == "bitrate"
    assert by_path[BETTER].repair_planned
    assert not by_path[WORSE].kept and by_path[WORSE].successor == BETTER
    assert "higher effective bit rate" in str(by_path[WORSE].quality_reason)
    sentence = rules.kept_because(list(by_path.values()))
    assert "repaired losslessly with the removal" in sentence
    # The 0.8.35 ranking kept the 128 kbps copy (the audit's finding).
    old = _rank(copies, OLD)
    assert old[WORSE].kept and not old[BETTER].kept
    assert "better integrity verdict" in str(old[BETTER].quality_reason)
    assert old[WORSE].repair is None


def test_a_gap_within_one_class_of_the_ladder_keeps_the_copy_that_needs_no_repair() -> None:
    copies = [_copy(BETTER, kbps=200, integrity="repairable"), _copy(WORSE, kbps=192)]

    by_path = _rank(copies)

    assert by_path[WORSE].kept and not by_path[BETTER].kept
    assert by_path[WORSE].repair is None


def test_the_steps_setting_sets_how_much_better_the_repairable_copy_must_be() -> None:
    copies = [_copy(BETTER, kbps=160, integrity="repairable"), _copy(WORSE, kbps=128)]
    assert _rank(copies)[BETTER].kept
    two_steps = aq.QualitySettings(repair_bitrate_steps=2)
    assert _rank(copies, two_steps)[WORSE].kept
    wider = [_copy(BETTER, kbps=192, integrity="repairable"), _copy(WORSE, kbps=128)]
    assert _rank(wider, two_steps)[BETTER].kept


def test_zero_steps_lets_the_measured_quality_decide_and_a_tie_keeps_the_clean_copy() -> None:
    always = aq.QualitySettings(repair_bitrate_steps=0)
    close = [_copy(BETTER, kbps=200, integrity="repairable"), _copy(WORSE, kbps=192)]
    tied = _rank(close, always)
    # Within the tie band nothing measured decides: the copy that needs no repair wins.
    assert tied[WORSE].kept and tied[BETTER].decided_by == "integrity"
    assert "no repair needed" in str(tied[BETTER].quality_reason)
    gap = [_copy(BETTER, kbps=256, integrity="repairable"), _copy(WORSE, kbps=224)]
    assert _rank(gap, always)[BETTER].kept


def test_a_vbr_copy_counts_at_its_mp3_equivalent_rate_on_the_ladder() -> None:
    # LAME -V 2 averaging 190 kbps counts 237.5 with the VBR credit: two steps above 160 kbps.
    copies = [
        _copy(BETTER, kbps=190, integrity="repairable", mode="vbr"),
        _copy(WORSE, kbps=160),
    ]
    assert _rank(copies)[BETTER].repair == "bitrate"


def test_a_better_clean_copy_still_wins_over_a_repairable_one() -> None:
    third = r"M:\Music\Main Library\Brothers Four\Greatest Hits\05 Greenfields.mp3"
    copies = [
        _copy(BETTER, kbps=192, integrity="repairable"),
        _copy(WORSE, kbps=128),
        _copy(third, kbps=256),
    ]
    by_path = _rank(copies)
    assert by_path[third].kept and not by_path[BETTER].kept


def test_a_damaged_copy_is_never_counted_as_repaired() -> None:
    copies = [_copy(BETTER, kbps=320, integrity="damaged"), _copy(WORSE, kbps=128)]
    assert _rank(copies)[WORSE].kept


def test_no_transcode_signs_where_the_clean_copies_have_them_earns_the_repair() -> None:
    genuine = aq.DecodedFacts(seconds=180.0, cutoff_hz=19_500.0, cutoff_sharpness_db=40.0)
    upconverted = aq.DecodedFacts(seconds=180.0, cutoff_hz=15_900.0, cutoff_sharpness_db=40.0)
    copies = [
        _copy(BETTER, kbps=192, integrity="repairable", decoded=genuine),
        _copy(WORSE, kbps=192, decoded=upconverted),
    ]
    views = [rules.quality_view(copy) for copy in copies]
    # The upconverted copy counts as the 128 kbps its cutoff implies: the gap earns the repair.
    assert aq.repair_reasons(views, DETAILED) == {BETTER: "bitrate"}
    assert _rank(copies)[BETTER].kept
    # Without the bit-rate route, the transcode signs alone earn it, unless that is off too.
    transcode_only = aq.QualitySettings(repair_bitrate_steps=6)
    assert aq.repair_reasons(views, transcode_only) == {BETTER: "transcode"}
    assert _rank(copies, transcode_only)[BETTER].repair == "transcode"
    off = aq.QualitySettings(repair_over_transcode=False, repair_bitrate_steps=6)
    assert aq.repair_reasons(views, off) == {}
    assert _rank(copies, off)[WORSE].kept


@pytest.mark.parametrize("settings", [DETAILED, REPAIRED_BASIC], ids=["detailed", "basic"])
def test_a_wrong_length_in_the_header_is_no_damage_but_errors_while_playing_are(
    settings: aq.QualitySettings,
) -> None:
    """0.9.10: both songs were decoded whole. Only what is wrong with the sound comes before the
    bit rate. What a repair fixes without touching the sound follows the setting."""

    whole = aq.DecodedFacts(seconds=180.0, decoded_seconds=180.0, decode_errors=0)
    low = _copy(WORSE, kbps=128, decoded=whole)
    header = _copy(BETTER, kbps=320, integrity="repairable", decoded=whole)
    kept = _rank([header, low], settings)
    assert kept[BETTER].kept and kept[BETTER].repair == "bitrate"
    assert kept[WORSE].successor == BETTER and kept[BETTER].repair_planned
    for damage in ({"decode_errors": 10}, {"decode_errors": 1}, {"decoded_seconds": 120.0}):
        for integrity in ("repairable", "pass", "not_checked"):
            noisy = replace(header, integrity=integrity)
            noisy = replace(noisy, quality=replace(noisy.quality, decoded=replace(whole, **damage)))
            ranked = _rank([noisy, low], settings)
            assert ranked[WORSE].kept and ranked[WORSE].repair is None, (damage, integrity)


def test_the_setting_that_prefers_a_copy_without_a_repair_is_obeyed() -> None:
    whole = aq.DecodedFacts(seconds=180.0, decoded_seconds=180.0, decode_errors=0)
    copies = [
        _copy(BETTER, kbps=320, integrity="repairable", decoded=whole),
        _copy(WORSE, kbps=128, decoded=whole),
    ]
    assert _rank(copies, OLD)[WORSE].kept


def test_lossless_always_comes_before_lossy_whatever_its_integrity() -> None:
    flac = r"M:\Music\Main Library\Brothers Four\Greenfields.flac"
    copies = [_copy(flac, kbps=900, lossless=True, codec="flac"), _copy(WORSE, kbps=320)]
    by_path = rules.rank_copies(copies, priority=PRIORITY, per_format_class=False, quality=DETAILED)
    assert by_path[0].facts.path == flac


def test_the_basic_model_counts_a_clearly_better_repairable_copy_as_passing() -> None:
    copies = [_copy(BETTER, kbps=192, integrity="repairable"), _copy(WORSE, kbps=128)]
    # The integrity first: 0.8.35 kept the 128 kbps copy.
    old = _rank(
        copies,
        aq.QualitySettings(model="basic", repairable_ranking="prefer_no_repair"),
        order="lossless_integrity_bitrate",
    )
    assert old[WORSE].kept
    new = _rank(copies, REPAIRED_BASIC, order="lossless_integrity_bitrate")
    assert new[BETTER].kept and new[BETTER].repair == "bitrate"
    assert rules.basic_repaired(copies, REPAIRED_BASIC) == {BETTER: "bitrate"}
    assert rules.basic_repaired(copies, None) == {}


def test_the_basic_model_prefers_the_copy_that_needs_no_repair_on_a_measured_tie() -> None:
    copies = [_copy(BETTER, kbps=192, integrity="repairable"), _copy(WORSE, kbps=192)]
    always = aq.QualitySettings(model="basic", repair_bitrate_steps=0)
    by_path = _rank(copies, always, order="lossless_integrity_bitrate")
    assert by_path[WORSE].kept and by_path[BETTER].decided_by == "repair"
    assert rules.criterion_label("repair").startswith("no repair needed")


# -- the per-format rule in kept albums' folders --------------------------------------------------


def _album(folder: str, suffix: str, count: int = 4) -> albums.AlbumUnit:
    tracks = [
        albums.AlbumTrack(
            path=f"{folder}\\{number:02d} Track {number}{suffix}",
            album="Big Ones",
            album_artist="Aerosmith",
            artist="Aerosmith",
            track_number=number,
        )
        for number in range(1, count + 1)
    ]
    (unit,) = albums.whole_album_units(tracks)
    return unit


def test_an_mp3_beside_a_flac_albums_files_is_kept_when_better_than_the_lossy_album_copy() -> None:
    flac = _album(r"M:\Music\Main Library\Aerosmith\Big Ones", ".flac")
    ipod = _album(r"M:\Music\Device Copies\Aerosmith\Big Ones", ".mp3")
    # The FLAC album's folder also holds a 263 kbps MP3 of track 1 (a second copy of the track).
    beside = r"M:\Music\Main Library\Aerosmith\Big Ones\01 Aerosmith - Walk on Water.mp3"
    flac_with_mp3 = albums.AlbumUnit(
        unit_id=flac.unit_id,
        folder=flac.folder,
        album=flac.album,
        album_artist=flac.album_artist,
        discs=flac.discs,
        paths=(*flac.paths, beside),
        positions={**flac.positions, albums.path_key(beside): (1, 1)},
    )
    units = {flac.unit_id: flac_with_mp3, ipod.unit_id: ipod}
    lossless = {flac.unit_id: True, ipod.unit_id: False}
    group = albums.CopyGroup(
        "g",
        "matching_fingerprint",
        (
            albums.GroupCopy(flac.paths[0], 1, flac.unit_id, True),
            albums.GroupCopy(beside, 2, flac.unit_id, False),
            albums.GroupCopy(ipod.paths[0], 3, ipod.unit_id, False),
        ),
    )
    ranking = albums.AlbumRanking(
        order=(flac.unit_id, ipod.unit_id),
        keys={flac.unit_id: (2,), ipod.unit_id: (1,)},
        names=("lossless_share",),
    )
    decided = albums.decide_albums(
        [group],
        units,
        rank_units=lambda _units: ranking,
        required_kinds=rules.REQUIRED_PROOF_KINDS["recording"],
        per_format_class=True,
        unit_lossless=lossless.__getitem__,
    )
    codes = {copy.path: (copy.kept, copy.code) for copy in decided.groups["g"].copies}
    assert codes[flac.paths[0]] == (True, "album_kept")
    assert codes[ipod.paths[0]] == (True, "album_kept")
    # 0.8.35 removed it (album_copy_removed) for the 128 kbps iPod album copy.
    assert codes[beside] == (True, "class_copy_kept")
    copy = next(item for item in decided.groups["g"].copies if item.path == beside)
    assert "other format class" in albums.copy_sentence(copy, decided.units, units)

    # A worse MP3 beside the FLAC files is still removed for the lossy album's copy.
    worse_group = albums.CopyGroup(
        "g",
        "matching_fingerprint",
        (
            albums.GroupCopy(flac.paths[0], 1, flac.unit_id, True),
            albums.GroupCopy(ipod.paths[0], 2, ipod.unit_id, False),
            albums.GroupCopy(beside, 3, flac.unit_id, False),
        ),
    )
    worse = albums.decide_albums(
        [worse_group],
        units,
        rank_units=lambda _units: ranking,
        required_kinds=rules.REQUIRED_PROOF_KINDS["recording"],
        per_format_class=True,
        unit_lossless=lossless.__getitem__,
    )
    codes = {copy.path: (copy.kept, copy.code) for copy in worse.groups["g"].copies}
    assert codes[beside] == (False, "album_copy_removed")
