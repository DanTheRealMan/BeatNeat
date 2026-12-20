"""The rating and play carry shared by every media server, and the star scale (0.8.63)."""

from __future__ import annotations

import pytest

from beatneat.domain.listener_history import (
    ListenerHistory,
    choose_rating,
    plan_history_carry,
    plays_to_add,
    points_to_stars,
    stars_to_points,
)
from beatneat.domain.plex_user_data import PlexUserData, plan_plex_carry


@pytest.mark.parametrize(
    ("points", "stars"),
    [(None, None), (0, None), (1, 1), (2, 1), (3, 2), (5, 3), (7, 4), (8, 4), (9, 5), (10, 5)],
)
def test_one_star_is_two_points_and_a_half_rounds_up(
    points: float | None, stars: int | None
) -> None:
    assert points_to_stars(points) == stars


@pytest.mark.parametrize(
    ("stars", "points"), [(None, None), (0, None), ("", None), (3, 6.0), ("5", 10.0), (9, 10.0)]
)
def test_stars_become_points(stars: object, points: float | None) -> None:
    assert stars_to_points(stars) == points


def test_the_rating_and_play_choices_are_plex_s_choices() -> None:
    assert choose_rating(None, 8.0, "prefer_kept") == 8.0
    assert choose_rating(6.0, 8.0, "prefer_kept") == 6.0
    assert choose_rating(6.0, 8.0, "prefer_highest") == 8.0
    assert choose_rating(6.0, None, "prefer_removed") == 6.0
    assert plays_to_add(3, [5, 0, 2], "add") == 7
    assert plays_to_add(3, [5], "highest") == 2
    assert plays_to_add(3, [5], "off") == 0
    with pytest.raises(ValueError):
        choose_rating(None, None, "average")
    with pytest.raises(ValueError):
        plays_to_add(0, [], "double")


def test_a_carry_adds_plays_and_keeps_the_later_play() -> None:
    carry = plan_history_carry(
        ListenerHistory(None, 2, 1_600_000_000), [ListenerHistory(8.0, 10, 1_700_000_000)]
    )
    assert carry.after == ListenerHistory(8.0, 12, 1_700_000_000)
    assert not carry.empty
    assert plan_history_carry(ListenerHistory(), []).empty
    kept = plan_history_carry(
        ListenerHistory(4.0, 1, None), [ListenerHistory(10.0, 3, 5)], play_count_policy="off"
    )
    assert kept.after == ListenerHistory(4.0, 1, None)


def test_plex_s_carry_is_unchanged_by_the_generalisation() -> None:
    target = PlexUserData.of(rating_key="1", guid="plex://a", user_rating=6, view_count=3)
    removed = PlexUserData.of(rating_key="2", guid="local://b", user_rating=9, view_count=4)
    plan = plan_plex_carry(target, [("old.mp3", removed)])
    assert (plan.rating_after, plan.plays_to_add) == (6.0, 4)
    plan = plan_plex_carry(
        target, [("old.mp3", removed)], rating_policy="prefer_highest", play_count_policy="highest"
    )
    assert (plan.rating_after, plan.plays_to_add) == (9.0, 1)


def test_history_documents_round_trip() -> None:
    history = ListenerHistory(8.0, 12, 1_700_000_000)
    assert ListenerHistory.from_document(history.document()) == history
    with pytest.raises(ValueError):
        ListenerHistory.from_document([])
