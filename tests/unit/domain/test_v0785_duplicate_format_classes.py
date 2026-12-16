"""0.7.85: duplicate copies, one per format class.

"For the 2,165 with the same songs duplicated, if there are duplicate tracks where one is in a
compressed format, and the other is in an uncompressed format, retain the best compressed track
and the best uncompressed track. Remove any additional redundant tracks." Setting
``duplicate_copies_keep_per_format_class``: ``per_format_class`` (default) or ``single_best``
(the 0.7.61-0.7.84 rule). Whole albums are never broken; of whole albums holding the same songs,
the best lossless album and the best lossy album are kept. Pure rules, no I/O.
"""

from __future__ import annotations

from collections.abc import Sequence

from beatneat.config import UserSettings
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules

PRIORITY = ("M:\\Music\\Unfiled", "M:\\Music\\Main Library", "*", "M:\\Music\\Device Copies")
REQUIRED = rules.REQUIRED_PROOF_KINDS["recording"]


def _copy(path: str, *, lossless: bool = False, kbps: int = 192) -> rules.CopyFacts:
    return rules.CopyFacts(
        path=path,
        lossless=lossless,
        bitrate=kbps * 1000,
        integrity="pass",
        tag_status="none",
    )


def _kept(ranked: Sequence[rules.RankedCopy]) -> list[str]:
    return [entry.facts.path for entry in ranked if entry.kept]


# Dave Matthews Band "Crash" (Plex: 17 folders), "Two Step": a FLAC rip, two MP3 rips and an
# iPod backup.
FLAC = "M:\\Music\\Main Library\\Dave Matthews Band\\Crash\\07 Two Step.flac"
MP3_320 = "M:\\Music\\Main Library\\Dave Matthews Band\\Crash (320)\\07 Two Step.mp3"
MP3_128 = "M:\\Music\\Assorted\\Dave Matthews Band\\Crash\\07 Two Step.mp3"
IPOD = "M:\\Music\\Device Copies\\iPod-1\\F07\\Two Step.mp3"


def test_the_setting_defaults_to_one_copy_per_format_class() -> None:
    assert UserSettings().duplicate_copies_keep_per_format_class == "per_format_class"
    assert rules.FORMAT_CLASS_RULES == ("per_format_class", "single_best")
    assert rules.format_class(True) == "lossless" and rules.format_class(False) == "lossy"


def test_the_best_copy_of_each_class_is_kept_and_the_rest_removed_for_its_own_class() -> None:
    copies = [
        _copy(IPOD, kbps=320),
        _copy(MP3_128, kbps=128),
        _copy(FLAC, lossless=True),
        _copy(MP3_320, kbps=320),
    ]

    ranked = rules.rank_copies(copies, priority=PRIORITY, per_format_class=True)

    assert _kept(ranked) == [FLAC, MP3_320]
    by_path = {entry.facts.path: entry for entry in ranked}
    assert by_path[FLAC].decided_by == "lossless"
    assert by_path[MP3_320].decided_by == "format_class" and by_path[MP3_320].successor is None
    # Every other lossy copy is removed in favour of the kept lossy copy.
    assert by_path[MP3_128].successor == MP3_320 and by_path[MP3_128].decided_by == "bitrate"
    assert by_path[IPOD].successor == MP3_320 and by_path[IPOD].decided_by == "location"
    sentence = rules.kept_because(ranked)
    assert "best copy of each format class" in sentence and "07 Two Step.mp3" in sentence


def test_single_best_keeps_one_copy_as_before() -> None:
    copies = [_copy(MP3_320, kbps=320), _copy(FLAC, lossless=True), _copy(MP3_128, kbps=128)]
    ranked = rules.rank_copies(copies, priority=PRIORITY, per_format_class=False)
    assert _kept(ranked) == [FLAC]
    assert {entry.successor for entry in ranked if not entry.kept} == {FLAC}


def test_copies_of_one_class_keep_one_copy_either_way() -> None:
    copies = [_copy(MP3_320, kbps=320), _copy(MP3_128, kbps=128), _copy(IPOD, kbps=320)]
    for per_class in (True, False):
        ranked = rules.rank_copies(copies, priority=PRIORITY, per_format_class=per_class)
        assert _kept(ranked) == [MP3_320]
    flacs = [
        _copy(FLAC, lossless=True),
        _copy(FLAC.replace("Main Library", "Assorted"), lossless=True),
    ]
    ranked = rules.rank_copies(flacs, priority=PRIORITY, per_format_class=True)
    assert _kept(ranked) == [FLAC]


# -- whole albums ---------------------------------------------------------------------------------


def _album(folder: str, suffix: str, count: int = 4) -> albums.AlbumUnit:
    tracks = [
        albums.AlbumTrack(
            path=f"{folder}\\{number:02d} Track {number}{suffix}",
            album="Crash",
            album_artist="Dave Matthews Band",
            artist="Dave Matthews Band",
            track_number=number,
        )
        for number in range(1, count + 1)
    ]
    (unit,) = albums.whole_album_units(tracks)
    return unit


def _groups(
    units: Sequence[albums.AlbumUnit], lossless: Sequence[bool], count: int = 4
) -> list[albums.CopyGroup]:
    return [
        albums.CopyGroup(
            f"g{index}",
            "same_recording",
            tuple(
                albums.GroupCopy(unit.paths[index], rank + 1, unit.unit_id, lossless[rank])
                for rank, unit in enumerate(units)
            ),
        )
        for index in range(count)
    ]


def _ranking(order: Sequence[str]) -> albums.AlbumRanking:
    keys = {unit: (len(order) - index,) for index, unit in enumerate(order)}
    return albums.AlbumRanking(order=tuple(order), keys=keys, names=("lossless_share",))


def test_of_whole_albums_the_best_lossless_and_the_best_lossy_album_are_kept() -> None:
    flac = _album("M:\\Music\\Main Library\\Dave Matthews Band\\Crash", ".flac")
    mp3_best = _album("M:\\Music\\Main Library\\Dave Matthews Band\\Crash (320)", ".mp3")
    mp3_worse = _album("M:\\Music\\Assorted\\Dave Matthews Band\\Crash", ".mp3")
    units = {unit.unit_id: unit for unit in (flac, mp3_best, mp3_worse)}
    lossless = {flac.unit_id: True, mp3_best.unit_id: False, mp3_worse.unit_id: False}
    order = [flac.unit_id, mp3_best.unit_id, mp3_worse.unit_id]
    groups = _groups([flac, mp3_best, mp3_worse], [True, False, False])

    decided = albums.decide_albums(
        groups,
        units,
        rank_units=lambda _units: _ranking(order),
        required_kinds=REQUIRED,
        per_format_class=True,
        unit_lossless=lossless.__getitem__,
    )

    assert decided.units[flac.unit_id].code == "kept_best"
    best_lossy = decided.units[mp3_best.unit_id]
    assert best_lossy.code == "kept_best" and best_lossy.decided_by == "format_class"
    assert best_lossy.detail == {"format_class": "lossy"}
    lost = decided.units[mp3_worse.unit_id]
    assert (lost.code, lost.beaten_by) == ("removed_whole", mp3_best.unit_id)
    for index, group in enumerate(groups):
        decision = decided.groups[group.group_id]
        codes = {copy.path: (copy.kept, copy.code, copy.successor) for copy in decision.copies}
        assert codes[flac.paths[index]] == (True, "album_kept", None)
        assert codes[mp3_best.paths[index]] == (True, "album_kept", None)
        assert codes[mp3_worse.paths[index]] == (
            False,
            "album_removed_whole",
            mp3_best.paths[index],
        )
    assert "best lossy album" in albums.unit_sentence(best_lossy, units)

    # The 0.7.66 rule: the best album only (both MP3 albums are removed whole).
    single = albums.decide_albums(
        groups,
        units,
        rank_units=lambda _units: _ranking(order),
        required_kinds=REQUIRED,
    )
    assert single.units[mp3_best.unit_id].code == "removed_whole"
    assert single.units[mp3_worse.unit_id].code == "removed_whole"


def test_an_album_is_removed_only_for_a_kept_album_of_its_own_class() -> None:
    flac = _album("M:\\Music\\Main Library\\Dave Matthews Band\\Crash", ".flac")
    mp3 = _album("M:\\Music\\Assorted\\Dave Matthews Band\\Crash", ".mp3")
    units = {flac.unit_id: flac, mp3.unit_id: mp3}
    lossless = {flac.unit_id: True, mp3.unit_id: False}
    decided = albums.decide_albums(
        _groups([flac, mp3], [True, False]),
        units,
        rank_units=lambda _units: _ranking([flac.unit_id, mp3.unit_id]),
        required_kinds=REQUIRED,
        per_format_class=True,
        unit_lossless=lossless.__getitem__,
    )
    # A FLAC album and an MP3 album of the same songs: both are kept (nothing is removed).
    assert {decision.code for decision in decided.units.values()} == {"kept_best"}
    assert not any(group.removes for group in decided.groups.values())


def test_loose_copies_keep_the_best_of_a_class_the_kept_albums_lack() -> None:
    album = _album("M:\\Music\\Main Library\\Dave Matthews Band\\Crash", ".mp3")
    loose_flac = "M:\\Music\\Downloads\\Two Step.flac"
    loose_flac_2 = "M:\\Music\\Device Copies\\Two Step.flac"
    loose_mp3 = "M:\\Music\\Device Copies\\Two Step.mp3"
    group = albums.CopyGroup(
        "g",
        "same_recording",
        (
            albums.GroupCopy(loose_flac, 1, None, True),
            albums.GroupCopy(loose_flac_2, 2, None, True),
            albums.GroupCopy(album.paths[1], 3, album.unit_id, False),
            albums.GroupCopy(loose_mp3, 4, None, False),
        ),
    )
    decided = albums.decide_albums(
        [group],
        {album.unit_id: album},
        rank_units=lambda units: _ranking(list(units)),
        required_kinds=REQUIRED,
        per_format_class=True,
        unit_lossless=lambda _unit: False,
    )
    codes = {
        copy.path: (copy.kept, copy.code, copy.successor) for copy in decided.groups["g"].copies
    }
    assert codes[album.paths[1]] == (True, "album_kept", None)
    assert codes[loose_flac] == (True, "format_class_kept", None)
    assert codes[loose_flac_2] == (False, "loose_removed", loose_flac)
    assert codes[loose_mp3] == (False, "loose_removed", album.paths[1])
    copy = next(copy for copy in decided.groups["g"].copies if copy.path == loose_flac)
    assert "best copy of its format class" in albums.copy_sentence(copy, decided.units, {})
