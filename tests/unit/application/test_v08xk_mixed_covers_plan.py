"""0.8.17: the plan of Use the album's main cover, album by album (``plan_album``).

The rules the service tests cannot reach with real files: stand-ins never vote and are offered
unchecked, an album whose only shared picture is a stand-in is left out, the album folder rule's
folder tie, unreadable pictures and tags, tracks without current facts, the write's bound, and the
grouping shared with Mixed covers. Synthetic facts only.
"""

from __future__ import annotations

from collections.abc import Sequence

from beatneat.application.album_index import AlbumEntry, AlbumTrack
from beatneat.application.cover_facts import CurrentFact
from beatneat.application.mixed_covers import (
    MAX_TRACKS_PER_ALBUM,
    MixedCoverRules,
    _Marks,
    is_compilation_owner,
    plan_album,
)
from beatneat.domain.cover_facts import picture_groups, summarize_pictures

A = ("a" * 64, "0000000000000000", 600, 600, 60_000)
A_LARGE = ("c" * 64, "0000000000000001", 1200, 1200, 200_000)  # a rendition of A
B = ("b" * 64, "ffffffffffffffff", 500, 500, 50_000)
SMALL = ("d" * 64, "f0f0f0f0f0f0f0f0", 200, 200, 9_000)


def _entry(records: Sequence[int], owner: str = "Juniper Vale") -> AlbumEntry:
    return AlbumEntry(
        key=f"{owner.casefold()}\x1fglasshouse",
        title="Glasshouse",
        owner=owner,
        tracks=len(records),
        with_cover=len(records),
        discs=1,
        year_min=2019,
        year_max=2019,
        genre=None,
        formats=("mp3",),
        added_at="",
        live_genre_tracks=0,
        record_ids=tuple(records),
        cover_record_id=records[0] if records else None,
        first_title=None,
    )


def _tracks(folders: dict[int, str]) -> dict[int, AlbumTrack]:
    return {
        record: AlbumTrack(
            record_id=record,
            path=f"{folder}\\{record:02d}.mp3",
            title=f"Song {record}",
            artist="Juniper Vale",
            album="Glasshouse",
            album_artist="Juniper Vale",
            date=None,
            artwork_count=1,
            review_state="not_ready",
            size_bytes=1000 + record,
            modified_time_ns=10_000 + record,
        )
        for record, folder in folders.items()
    }


def _facts(pictures: dict[int, object]) -> dict[int, CurrentFact]:
    facts: dict[int, CurrentFact] = {}
    for record, picture in pictures.items():
        if isinstance(picture, str):
            facts[record] = CurrentFact(picture, None)
        else:
            facts[record] = CurrentFact("picture", picture)  # type: ignore[arg-type]
    return facts


FOLDER = r"M:\Music\Main Library\Juniper Vale\Glasshouse"


def test_stand_ins_never_vote_and_are_offered_unchecked() -> None:
    # Three tracks carry B as a stand-in; two carry A: A is the main cover.
    pictures = {1: B, 2: B, 3: B, 4: A, 5: A}
    plan = plan_album(
        _entry(list(pictures)),
        _facts(pictures),
        _tracks(dict.fromkeys(pictures, FOLDER)),
        _Marks(stand_in=frozenset({1, 2, 3})),
        MixedCoverRules(),
    )
    assert plan.offered and plan.main is not None
    assert plan.main.picture.sha256 == A[0]
    assert [track.record_id for track in plan.odd] == [1, 2, 3]
    assert all(track.protection == "stand_in" and not track.checked for track in plan.odd)
    assert plan.checked_tracks == 0


def test_an_album_whose_shared_pictures_are_stand_ins_is_left_out() -> None:
    pictures = {1: B, 2: B, 3: A}
    plan = plan_album(
        _entry(list(pictures)),
        _facts(pictures),
        _tracks(dict.fromkeys(pictures, FOLDER)),
        _Marks(stand_in=frozenset({1, 2, 3})),
        MixedCoverRules(),
    )
    assert plan.skipped == "stand_in_only" and "stand-in" in plan.why()


def test_the_largest_rendition_never_comes_from_a_stand_in() -> None:
    pictures = {1: A, 2: A, 3: A_LARGE, 4: B}
    plan = plan_album(
        _entry(list(pictures)),
        _facts(pictures),
        _tracks(dict.fromkeys(pictures, FOLDER)),
        _Marks(stand_in=frozenset({3})),
        MixedCoverRules(),
    )
    assert plan.main is not None and plan.main.picture.sha256 == A[0]
    assert plan.main.source_record_id == 1
    # Without the mark the larger rendition is the source.
    plan = plan_album(
        _entry(list(pictures)),
        _facts(pictures),
        _tracks(dict.fromkeys(pictures, FOLDER)),
        _Marks(),
        MixedCoverRules(),
    )
    assert plan.main is not None and plan.main.source_record_id == 3
    assert plan.main.renditions == 2 and plan.main.tracks == 3


def test_the_album_folder_rule_leaves_a_folder_tie_alone() -> None:
    pictures = {1: A, 2: A, 3: B, 4: B}
    folders = {
        1: FOLDER,
        2: FOLDER,
        3: r"M:\Music\Device Copies\F01",
        4: r"M:\Music\Device Copies\F01",
    }
    plan = plan_album(
        _entry(list(pictures)),
        _facts(pictures),
        _tracks(folders),
        _Marks(),
        MixedCoverRules(main_cover="album_folder", ties="leave"),
    )
    assert plan.skipped == "tie" and "two folders" in plan.why()
    # 0.8.19: by default the tie waits for the user's pick, each folder's picture a
    # candidate.
    plan = plan_album(
        _entry(list(pictures)),
        _facts(pictures),
        _tracks(folders),
        _Marks(),
        MixedCoverRules(main_cover="album_folder"),
    )
    assert plan.needs_choice and "two folders" in plan.why()
    assert [candidate.choice for candidate in plan.candidates] == [A[0], B[0]]


def test_unreadable_pictures_are_odd_and_unreadable_tags_and_missing_facts_are_counted() -> None:
    pictures: dict[int, object] = {
        1: A,
        2: A,
        3: A,
        4: "picture_unreadable",
        5: "no_picture",
        6: "tag_unreadable",
        7: B,
    }
    entry = _entry([*pictures, 8])
    plan = plan_album(
        entry,
        _facts(pictures),
        _tracks(dict.fromkeys([*pictures, 8], FOLDER)),
        _Marks(waiting=frozenset({7})),
        MixedCoverRules(),
    )
    reasons = {track.record_id: (track.reason, track.protection) for track in plan.odd}
    assert reasons == {
        4: ("unreadable_picture", None),
        5: ("no_picture", None),
        7: ("different_picture", "waiting"),
    }
    assert plan.tracks_unreadable_tag == 1 and plan.tracks_without_facts == 1
    assert "no current cover facts" in plan.why()


def test_reviewed_and_kept_covers_are_protected() -> None:
    pictures = {1: A, 2: A, 3: B, 4: B, 5: A}
    plan = plan_album(
        _entry(list(pictures)),
        _facts(pictures),
        _tracks(dict.fromkeys(pictures, FOLDER)),
        _Marks(reviewed=frozenset({3}), kept=frozenset({4})),
        MixedCoverRules(),
    )
    assert {track.record_id: track.protection for track in plan.odd} == {3: "reviewed", 4: "kept"}


def test_more_odd_tracks_than_one_write_takes_are_left_out() -> None:
    count = MAX_TRACKS_PER_ALBUM + 1
    pictures: dict[int, object] = {record: A for record in range(1, count + 3)}
    pictures.update({record: "no_picture" for record in range(count + 3, 2 * count + 4)})
    plan = plan_album(
        _entry(list(pictures)),
        _facts(pictures),
        _tracks(dict.fromkeys(pictures, FOLDER)),
        _Marks(),
        MixedCoverRules(),
    )
    # One picture and missing covers only: not mixed, so nothing to plan.
    assert plan.skipped == "not_mixed"
    pictures[1] = B
    plan = plan_album(
        _entry(list(pictures)),
        _facts(pictures),
        _tracks(dict.fromkeys(pictures, FOLDER)),
        _Marks(),
        MixedCoverRules(),
    )
    assert plan.skipped == "too_many"


def test_compilation_owners() -> None:
    assert is_compilation_owner("Various Artists")
    assert is_compilation_owner("VA") and is_compilation_owner("Verschiedene Interpreten")
    assert not is_compilation_owner("Juniper Vale") and not is_compilation_owner("")


def test_the_grouping_is_the_mixed_covers_grouping() -> None:
    pictures = [A, A, A_LARGE, B, SMALL]
    groups = picture_groups(pictures)
    assert [item.sha256 for item in groups[0]] == [A[0], A_LARGE[0]]
    summary = summarize_pictures(pictures)
    assert summary.groups == tuple(sum(item.count for item in group) for group in groups)
    assert summary.mixed and summary.short_side == 600


def test_a_folder_keeps_its_path_s_own_separators() -> None:
    """0.8.17: CI on Linux found POSIX folders rewritten with backslashes."""

    from beatneat.application.mixed_covers import folder_of

    assert folder_of(r"M:\Music\Glasshouse\01.mp3") == r"M:\Music\Glasshouse"
    assert folder_of(r"\\nas\music\A\01.mp3") == r"\\nas\music\A"
    assert folder_of("/srv/music/Glasshouse/01.mp3") == "/srv/music/Glasshouse"
    assert folder_of("M:/Music/Glasshouse/01.mp3") == "M:/Music/Glasshouse"


def test_equal_renditions_take_the_file_whose_path_sorts_first() -> None:
    """0.8.17: CI on Linux scanned 03.mp3 first; the source must not follow the scan order."""

    pictures = {3: A, 2: A, 1: A, 4: B}
    plan = plan_album(
        _entry([3, 2, 1, 4]),
        _facts(pictures),
        _tracks(dict.fromkeys(pictures, FOLDER)),
        _Marks(),
        MixedCoverRules(),
    )
    assert plan.offered and plan.main is not None
    assert plan.main.source_record_id == 1
    assert plan.main.source_path == rf"{FOLDER}\01.mp3"
