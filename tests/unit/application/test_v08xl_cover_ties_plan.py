"""0.8.19: the plan of a tied album, album by album (``plan_album``). Synthetic facts.

A tie lists its candidates (never decided automatically), stand-ins never count, a choice picks
any rendition of a tied group, and ``leave`` keeps 0.8.17's behaviour.
"""

from __future__ import annotations

from tests.unit.application.test_v08xk_mixed_covers_plan import (
    A_LARGE,
    FOLDER,
    A,
    B,
    _entry,
    _facts,
    _tracks,
)

from beatneat.application.mixed_covers import (
    AlbumCoverPlan,
    MixedCoverRules,
    MixedCoversPlan,
    TieChoice,
    _Marks,
    plan_album,
)

C = ("e" * 64, "00ff00ff00ff00ff", 800, 800, 90_000)


def _plan(
    pictures: dict[int, object],
    marks: _Marks | None = None,
    *,
    ties: TieChoice = "ask",
    choice: str | None = None,
) -> AlbumCoverPlan:
    return plan_album(
        _entry(list(pictures)),
        _facts(pictures),
        _tracks(dict.fromkeys(pictures, FOLDER)),
        marks or _Marks(),
        MixedCoverRules(ties=ties),
        choice,
    )


def test_a_three_way_tie_lists_three_candidates_with_their_own_odd_tracks() -> None:
    pictures = {1: A, 2: A, 3: B, 4: B, 5: C, 6: C}
    plan = _plan(pictures)
    assert plan.needs_choice and plan.status == "needs_choice" and plan.main is None
    # Listed as the Mixed covers grouping orders them (the largest first); none is preselected.
    assert [candidate.choice for candidate in plan.candidates] == [C[0], A[0], B[0]]
    for candidate, own in zip(plan.candidates, ((5, 6), (1, 2), (3, 4)), strict=True):
        assert candidate.main.tracks == 2 and candidate.skipped is None
        assert {track.record_id for track in candidate.odd} == set(pictures) - set(own)
    document = plan.document()
    assert document["status"] == "needs_choice" and len(document["candidates"]) == 3
    assert document["candidates"][0]["choice"] == C[0] and document["choice"] is None


def test_a_choice_picks_its_group_by_any_rendition() -> None:
    pictures = {1: A, 2: A_LARGE, 3: B, 4: B}
    # The A group's largest rendition (A_LARGE) is its candidate's picture.
    (first, _second) = _plan(pictures).candidates
    assert first.choice == A_LARGE[0] and first.main.renditions == 2
    for chosen in (A[0], A_LARGE[0]):
        plan = _plan(pictures, choice=chosen)
        assert plan.offered and plan.choice == chosen
        assert plan.main is not None and plan.main.picture.sha256 == A_LARGE[0]
        assert [track.record_id for track in plan.odd] == [3, 4]
        assert len(plan.candidates) == 2


def test_stand_ins_never_count_so_one_real_candidate_is_no_tie() -> None:
    pictures = {1: A, 2: A, 3: B, 4: B}
    for stand_in in ({3}, {3, 4}):
        plan = _plan(pictures, _Marks(stand_in=frozenset(stand_in)))
        assert plan.offered and not plan.candidates
        assert plan.main is not None and plan.main.picture.sha256 == A[0]


def test_leave_keeps_the_tie_out_and_a_mismatched_choice_is_left_out() -> None:
    pictures = {1: A, 2: A, 3: B, 4: B}
    left = _plan(pictures, ties="leave")
    assert left.skipped == "tie" and not left.candidates and "Choose a cover" in left.why()
    mismatch = _plan(pictures, choice=C[0])
    assert mismatch.skipped == "choice_mismatch" and len(mismatch.candidates) == 2


def test_the_totals_count_the_albums_needing_a_choice() -> None:
    tied = _plan({1: A, 2: A, 3: B, 4: B})
    clear = _plan({1: A, 2: A, 3: B})
    plan = MixedCoversPlan(albums=(tied, clear), rules=MixedCoverRules(), seconds=0.0)
    totals = plan.totals()
    assert totals["albums_needing_choice"] == 1 and totals["albums_offered"] == 1
    assert totals["albums_skipped"] == 0 and totals["skipped_by_reason"] == {}
