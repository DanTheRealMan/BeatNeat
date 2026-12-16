"""0.7.66: whole albums are kept together, the pure rules (domain/duplicate_albums).

The duplicate-albums rule: a singular track with better characteristics than the same track
in a whole album is kept too; of two or more whole albums the best is kept. Album units, the
album ranking and the decisions (rule 1, rule 2, partial overlap, mixed per-track quality, same-
folder copies, blocked and incompletely named albums) without I/O.
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules

FILED = "M:\\Music\\Main Library\\My Music\\Rush\\A Farewell To Kings"
ARCHIVE = "M:\\Music\\Shared Archive\\Rush\\A Farewell To Kings"
PRIORITY = ("M:\\Music\\Unfiled", "M:\\Music\\Main Library", "*", "M:\\Music\\Device Copies")


def _tracks(
    folder: str,
    numbers: Sequence[int],
    *,
    album: str = "A Farewell To Kings",
    album_artist: str | None = "Rush",
    artist: str = "Rush",
    total: int | None = None,
    disc: int | None = None,
) -> list[albums.AlbumTrack]:
    return [
        albums.AlbumTrack(
            path=(
                f"{folder}\\{disc}-{number:02d} Track {number}.mp3"
                if disc
                else f"{folder}\\{number:02d} Track {number}.mp3"
            ),
            album=album,
            album_artist=album_artist,
            artist=artist,
            track_number=number,
            track_total=total,
            disc_number=disc,
        )
        for number in numbers
    ]


# -- album units -------------------------------------------------------------------------------


def test_a_folder_holding_every_track_is_a_whole_album() -> None:
    (unit,) = albums.whole_album_units(_tracks(FILED, range(1, 7)))

    assert unit.track_count == 6 and unit.discs == ((1, 6),)
    assert unit.album == "A Farewell To Kings" and unit.album_artist == "Rush"
    assert unit.folder == FILED
    assert unit.position(f"{FILED}\\03 Track 3.mp3") == (1, 3)
    assert unit.position(f"{FILED.upper()}\\03 TRACK 3.MP3") == (1, 3)
    document = unit.document()
    assert document["whole"] is True and document["discs"] == [{"disc": 1, "tracks": 6}]


def test_a_missing_track_a_short_album_or_a_track_total_beyond_the_files_is_not_whole() -> None:
    assert albums.whole_album_units(_tracks(FILED, [1, 2, 4, 5, 6])) == []
    assert albums.whole_album_units(_tracks(FILED, range(1, 4))) == []
    assert albums.whole_album_units(_tracks(FILED, range(1, 4)), min_tracks=3) != []
    assert albums.whole_album_units(_tracks(FILED, range(1, 7), total=8)) == []
    (unit,) = albums.whole_album_units(_tracks(FILED, range(1, 7), total=6))
    assert unit.track_count == 6
    with pytest.raises(ValueError):
        albums.whole_album_units([], min_tracks=1)


def test_copies_in_one_folder_do_not_break_or_double_count_an_album() -> None:
    tracks = _tracks(FILED, range(1, 5))
    copy = albums.AlbumTrack(
        path=f"{FILED}\\03 Track 3-Copy(1).mp3",
        album="A Farewell To Kings",
        album_artist="Rush",
        artist="Rush",
        track_number=3,
    )
    (unit,) = albums.whole_album_units([*tracks, copy])

    assert unit.track_count == 4 and len(unit.paths) == 5
    assert unit.position(copy.path) == (1, 3)


def test_discs_album_tags_and_the_album_artist_fallback() -> None:
    two_discs = [
        *_tracks(FILED, range(1, 4), disc=1),
        *_tracks(FILED, range(1, 3), disc=2),
    ]
    (unit,) = albums.whole_album_units(two_discs)
    assert unit.discs == ((1, 3), (2, 2)) and unit.track_count == 5

    # A folder of two albums: each is judged on its own files.
    mixed = [*_tracks(ARCHIVE, range(1, 5)), *_tracks(ARCHIVE, [1, 2], album="Hemispheres")]
    (only,) = albums.whole_album_units(mixed)
    assert only.album == "A Farewell To Kings"

    # The album artist falls back to the artist; files without a track number are no members.
    fallback = _tracks(ARCHIVE, range(1, 5), album_artist=None)
    loose = albums.AlbumTrack(f"{ARCHIVE}\\Bonus.mp3", "A Farewell To Kings", None, "Rush", None)
    (unit,) = albums.whole_album_units([*fallback, loose])
    assert unit.album_artist == "Rush" and loose.path not in unit.paths

    # Two copies of one album in two folders are two units.
    assert (
        len(
            albums.whole_album_units([*_tracks(ARCHIVE, range(1, 5)), *_tracks(FILED, range(1, 5))])
        )
        == 2
    )


# -- sync-tool version folders -----------------------------------------------------------------


def test_a_sync_tools_version_folder_ranks_last_in_the_folder_fit() -> None:
    saved = "M:\\Music\\Main Library\\_gsdata_\\_saved_\\Rush\\A Farewell To Kings\\01 Xanadu.mp3"
    tags = {"album": "A Farewell To Kings", "artist": "Rush", "album_artist": "Rush"}

    assert rules.sync_backup_folder(saved) == "_gsdata_"
    assert rules.sync_backup_folder("M:\\Music\\_saved_.mp3") is None
    assert rules.folder_fit(saved, **tags).code == "artist_album"
    fit = rules.folder_fit(saved, **tags, rank_sync_backups_last=True)
    assert fit.code == "sync_backup_folder" and fit.rank == 0
    assert fit.label == "a sync tool's version or backup folder (_gsdata_)"
    for name in (".stversions", "#recycle", "@Recycle", "$RECYCLE.BIN", "#snapshot"):
        assert rules.sync_backup_folder(f"M:\\Music\\{name}\\Rush\\x.mp3") == name


# -- album ranking -----------------------------------------------------------------------------


def _facts(
    unit: albums.AlbumUnit, kbps: Sequence[int], *, lossless: bool = False, integrity: str = "pass"
) -> albums.AlbumFacts:
    copies = tuple(
        rules.CopyFacts(
            path=path,
            lossless=lossless,
            bitrate=rate * 1000,
            integrity=integrity,
            tag_status="none",
        )
        for path, rate in zip(unit.paths, kbps, strict=True)
    )
    return albums.AlbumFacts(unit=unit, copies=copies)


def _units() -> tuple[albums.AlbumUnit, albums.AlbumUnit]:
    filed, archive = albums.whole_album_units(
        [*_tracks(FILED, range(1, 5)), *_tracks(ARCHIVE, range(1, 5))]
    )
    assert filed.folder == FILED
    return filed, archive


def test_albums_rank_by_lossless_share_mean_bit_rate_integrity_then_location() -> None:
    filed, archive = _units()

    ranking = albums.rank_albums(
        [_facts(filed, [320, 320, 128, 128]), _facts(archive, [128, 128, 320, 320])],
        priority=PRIORITY,
    )
    # Mixed per-track quality: equal means, the location decides; the album is not split.
    assert ranking.order == (filed.unit_id, archive.unit_id)
    assert ranking.deciding(filed.unit_id, archive.unit_id) == "location"
    assert ranking.summaries[archive.unit_id]["mean_bitrate_kbps"] == 224.0

    better = albums.rank_albums(
        [_facts(filed, [192] * 4), _facts(archive, [256] * 4)], priority=PRIORITY
    )
    assert better.order[0] == archive.unit_id
    assert better.deciding(archive.unit_id, filed.unit_id) == "bitrate"

    lossless = albums.rank_albums(
        [_facts(filed, [320] * 4), _facts(archive, [900] * 4, lossless=True)], priority=PRIORITY
    )
    assert lossless.deciding(archive.unit_id, filed.unit_id) == "lossless_share"

    damaged = albums.rank_albums(
        [_facts(filed, [320] * 4, integrity="fail"), _facts(archive, [128] * 4)],
        priority=PRIORITY,
        order="lossless_integrity_bitrate",
    )
    assert damaged.order[0] == archive.unit_id
    assert damaged.deciding(archive.unit_id, filed.unit_id) == "integrity"


def test_the_best_copy_of_each_position_ranks_an_album() -> None:
    tracks = _tracks(FILED, range(1, 5))
    copy = albums.AlbumTrack(
        f"{FILED}\\02 Track 2-Copy(1).mp3", "A Farewell To Kings", "Rush", "Rush", 2
    )
    (unit,) = albums.whole_album_units([*tracks, copy])
    facts = {
        albums.path_key(track.path): rules.CopyFacts(
            path=track.path, lossless=False, bitrate=128_000, integrity="pass", tag_status="none"
        )
        for track in [*tracks, copy]
    }
    facts[albums.path_key(copy.path)] = rules.CopyFacts(
        path=copy.path, lossless=False, bitrate=320_000, integrity="pass", tag_status="none"
    )

    best = albums.best_copies(unit, facts)

    assert [item.path for item in best][1] == copy.path and len(best) == 4


# -- decisions ---------------------------------------------------------------------------------


def _ranking(order: Sequence[str]) -> albums.AlbumRanking:
    keys = {unit: (len(order) - index,) for index, unit in enumerate(order)}
    return albums.AlbumRanking(order=tuple(order), keys=keys, names=("bitrate",))


def _group(
    group_id: str, *copies: tuple[str, int, str | None], proof: str = "identical_audio"
) -> albums.CopyGroup:
    return albums.CopyGroup(
        group_id,
        proof,
        tuple(albums.GroupCopy(path, rank, unit) for path, rank, unit in copies),
    )


REQUIRED = rules.REQUIRED_PROOF_KINDS["recording"]


def _codes(decision: albums.GroupDecision) -> dict[str, tuple[bool, str]]:
    return {copy.path: (copy.kept, copy.code) for copy in decision.copies}


def test_rule_1_a_better_loose_copy_is_kept_too_and_a_worse_one_removed() -> None:
    (unit,) = albums.whole_album_units(_tracks(FILED, range(1, 5)))
    album_copy = unit.paths[1]
    better = albums.decide_albums(
        [_group("g", ("M:\\Loose\\Track 2.mp3", 1, None), (album_copy, 2, unit.unit_id))],
        {unit.unit_id: unit},
        rank_units=_ranking,
        required_kinds=REQUIRED,
    )
    decision = better.groups["g"]
    assert decision.rule == "whole_album" and not decision.removes
    assert _codes(decision) == {
        "M:\\Loose\\Track 2.mp3": (True, "loose_kept_too"),
        album_copy: (True, "album_kept"),
    }
    assert better.units[unit.unit_id].code == "kept_only"

    worse = albums.decide_albums(
        [_group("g", (album_copy, 1, unit.unit_id), ("M:\\iPod\\Track 2.mp3", 2, None))],
        {unit.unit_id: unit},
        rank_units=_ranking,
        required_kinds=REQUIRED,
    )
    (removed,) = [copy for copy in worse.groups["g"].copies if not copy.kept]
    assert (removed.code, removed.successor) == ("loose_removed", album_copy)


def test_rule_1_with_several_loose_copies_keeps_the_best_loose_one_only() -> None:
    (unit,) = albums.whole_album_units(_tracks(FILED, range(1, 5)))
    album_copy = unit.paths[0]
    decided = albums.decide_albums(
        [
            _group(
                "g",
                ("M:\\Loose\\A.mp3", 1, None),
                ("M:\\Loose\\B.mp3", 2, None),
                (album_copy, 3, unit.unit_id),
                ("M:\\Loose\\C.mp3", 4, None),
            )
        ],
        {unit.unit_id: unit},
        rank_units=_ranking,
        required_kinds=REQUIRED,
    )
    codes = _codes(decided.groups["g"])
    assert codes["M:\\Loose\\A.mp3"] == (True, "loose_kept_too")
    assert codes[album_copy] == (True, "album_kept")
    assert codes["M:\\Loose\\B.mp3"] == (False, "loose_removed")
    assert codes["M:\\Loose\\C.mp3"] == (False, "loose_removed")
    successors = {copy.path: copy.successor for copy in decided.groups["g"].copies}
    assert successors["M:\\Loose\\B.mp3"] == "M:\\Loose\\A.mp3"


def _pair_groups(
    first: albums.AlbumUnit, second: albums.AlbumUnit, ranks: Sequence[tuple[int, int]]
) -> list[albums.CopyGroup]:
    return [
        _group(
            f"g{index}",
            (first.paths[index], ranks[index][0], first.unit_id),
            (second.paths[index], ranks[index][1], second.unit_id),
        )
        for index in range(len(ranks))
    ]


def test_rule_2_a_full_duplicate_album_is_removed_whole_even_with_mixed_track_quality() -> None:
    filed, archive = _units()
    units = {filed.unit_id: filed, archive.unit_id: archive}
    # Per track, the Shared Archive copy is better for tracks 3 and 4: the per-track rule split both
    # albums.
    groups = _pair_groups(filed, archive, [(1, 2), (1, 2), (2, 1), (2, 1)])

    decided = albums.decide_albums(
        groups,
        units,
        rank_units=lambda _units: _ranking([filed.unit_id, archive.unit_id]),
        required_kinds=REQUIRED,
    )

    assert decided.units[filed.unit_id].code == "kept_best"
    lost = decided.units[archive.unit_id]
    assert (lost.code, lost.beaten_by) == ("removed_whole", filed.unit_id)
    for index, group in enumerate(groups):
        codes = _codes(decided.groups[group.group_id])
        assert codes[filed.paths[index]] == (True, "album_kept")
        assert codes[archive.paths[index]] == (False, "album_removed_whole")
        assert decided.groups[group.group_id].rule == "album_vs_album"
    assert decided.clusters[lost.cluster_id or ""] == (filed.unit_id, archive.unit_id)
    assert set(decided.unit_groups(archive.unit_id)) == {"g0", "g1", "g2", "g3"}
    assert "removed whole" in albums.unit_sentence(lost, units)


def test_rule_2_albums_that_only_partly_overlap_are_both_kept() -> None:
    standard = albums.whole_album_units(_tracks(ARCHIVE, range(1, 5)))[0]
    deluxe = albums.whole_album_units(_tracks(FILED, range(1, 7)))[0]
    units = {standard.unit_id: standard, deluxe.unit_id: deluxe}
    groups = _pair_groups(standard, deluxe, [(1, 2)] * 4)

    # The four-track album is better, so the six-track album would lose; two of its tracks have
    # no copy there: both stay whole.
    decided = albums.decide_albums(
        groups,
        units,
        rank_units=lambda _units: _ranking([standard.unit_id, deluxe.unit_id]),
        required_kinds=REQUIRED,
    )
    overlap = decided.units[deluxe.unit_id]
    assert overlap.code == "overlap_kept"
    assert overlap.detail["positions_without_proven_copy"] == [[1, 5], [1, 6]]
    assert not any(decision.removes for decision in decided.groups.values())
    assert "only partly overlap" in albums.unit_sentence(overlap, units)

    # The other way round the four-track album is covered by the six-track one.
    reverse = albums.decide_albums(
        groups,
        units,
        rank_units=lambda _units: _ranking([deluxe.unit_id, standard.unit_id]),
        required_kinds=REQUIRED,
    )
    assert reverse.units[standard.unit_id].code == "removed_whole"


def test_a_weak_proof_blocked_or_incompletely_named_album_is_kept() -> None:
    filed, archive = _units()
    units = {filed.unit_id: filed, archive.unit_id: archive}
    ranking = lambda _units: _ranking([filed.unit_id, archive.unit_id])  # noqa: E731
    groups = _pair_groups(filed, archive, [(1, 2)] * 4)
    weak = [
        *groups[:3],
        _group(
            "g3",
            (filed.paths[3], 1, filed.unit_id),
            (archive.paths[3], 2, archive.unit_id),
            proof="same_recording",
        ),
    ]

    proven = albums.decide_albums(
        weak, units, rank_units=ranking, required_kinds=rules.REQUIRED_PROOF_KINDS["fingerprint"]
    )
    assert proven.units[archive.unit_id].code == "overlap_kept"

    blocked = albums.decide_albums(
        groups,
        units,
        rank_units=ranking,
        required_kinds=REQUIRED,
        blocked=frozenset({archive.unit_id}),
    )
    assert blocked.units[archive.unit_id].code == "blocked_kept"
    assert not any(decision.removes for decision in blocked.groups.values())

    named = albums.decide_albums(
        groups[:2], units, rank_units=ranking, required_kinds=REQUIRED, complete=lambda _unit: False
    )
    assert named.units[archive.unit_id].code == "split_selection"
    assert not any(decision.removes for decision in named.groups.values())


def test_same_folder_copies_in_the_kept_album_follow_the_per_track_rule() -> None:
    tracks = _tracks(FILED, range(1, 5))
    copy_path = f"{FILED}\\03 Track 3-Copy(1).mp3"
    copy = albums.AlbumTrack(copy_path, "A Farewell To Kings", "Rush", "Rush", 3)
    (unit,) = albums.whole_album_units([*tracks, copy])

    decided = albums.decide_albums(
        [_group("g", (tracks[2].path, 1, unit.unit_id), (copy_path, 2, unit.unit_id))],
        {unit.unit_id: unit},
        rank_units=_ranking,
        required_kinds=REQUIRED,
    )
    codes = _codes(decided.groups["g"])
    assert codes[copy_path] == (False, "album_copy_removed")
    assert codes[tracks[2].path] == (True, "album_kept")


def test_a_group_without_whole_albums_keeps_the_per_track_rule() -> None:
    decided = albums.decide_albums(
        [_group("g", ("M:\\A.mp3", 1, None), ("M:\\B.mp3", 2, None))],
        {},
        rank_units=_ranking,
        required_kinds=REQUIRED,
    )
    assert _codes(decided.groups["g"]) == {
        "M:\\A.mp3": (True, "per_track_kept"),
        "M:\\B.mp3": (False, "per_track_removed"),
    }
    assert decided.groups["g"].rule == "per_track"
