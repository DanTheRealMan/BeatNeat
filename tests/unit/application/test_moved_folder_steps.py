"""The bar and the time left of a takeover (0.9.13)."""

from __future__ import annotations

import pytest

from beatneat.application.moved_folder_steps import (
    CHECKING_COPY,
    COPYING,
    LOOKING,
    TAKING,
    Steps,
    expected_seconds,
)

_ALL = (LOOKING, COPYING, CHECKING_COPY, TAKING)


class _Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


def test_a_bigger_library_takes_longer() -> None:
    small = expected_seconds(_ALL, songs=1_000, size_bytes=10_000_000)
    large = expected_seconds(_ALL, songs=300_000, size_bytes=13_000_000_000)
    assert set(small) == set(_ALL) and all(large[step] > small[step] for step in _ALL)
    assert 30 < large[TAKING] < 60 and large[COPYING] > 60


def test_records_at_the_new_place_take_time_too() -> None:
    """The new folder was scanned before the takeover: each song has a record there to set aside."""

    free = expected_seconds(_ALL, songs=300_000, size_bytes=1_000_000_000)
    taken = expected_seconds(_ALL, songs=300_000, size_bytes=1_000_000_000, there=300_000)
    assert taken[TAKING] > 1.5 * free[TAKING] and taken[LOOKING] == free[LOOKING]
    more = expected_seconds(_ALL, songs=300_000, size_bytes=1_000_000_000, there=900_000)
    assert more == taken  # Records of other files stay where they are.


def test_one_bar_over_all_steps() -> None:
    clock, told = _Clock(), list[tuple[int, int, str]]()
    steps = Steps(
        lambda *news: told.append(news),
        1_000,
        {LOOKING: 10, COPYING: 20, TAKING: 70},
        clock=clock,
    )
    steps.begin(LOOKING)
    assert told == [(0, 1_000, LOOKING)]
    clock.now += 5
    steps.beat()
    assert told[-1] == (50, 1_000, LOOKING)
    steps.beat()
    steps.begin(LOOKING)
    assert len(told) == 2, "not more often than it is read"
    clock.now += 5
    steps.begin(COPYING)
    assert told[-1] == (100, 1_000, COPYING)
    clock.now += 20
    steps.begin(TAKING)
    assert told[-1] == (300, 1_000, TAKING) and round(steps.seconds_left()) == 70
    for _more in range(20):  # it takes far longer than expected: the bar still moves
        before = told[-1][0]
        clock.now += 20
        steps.beat()
        assert before < told[-1][0] < 1_000, "and it is not done before it is"


def _run(took: dict[str, float], expected: dict[str, float]) -> list[tuple[float, float]]:
    """Every quarter of a second: what the bar says of the time left, and how much was left."""

    clock, found = _Clock(), list[tuple[float, float]]()
    began, whole = clock.now, sum(took.values())
    shares = [0.0]

    def told(done: int, total: int, _step: str) -> None:
        passed, share = clock.now - began, done / total
        assert share >= shares[-1], "the bar never goes back"
        shares.append(share)
        if passed >= 5:
            found.append((passed * (1 - share) / share, whole - passed))

    steps = Steps(told, 300_000, expected, clock=clock)
    for step, seconds in took.items():
        steps.begin(step)
        for _quarter in range(round(seconds * 4)):
            clock.now += 0.25
            steps.beat()
    return found


@pytest.mark.parametrize("slower", [1, 2.5, 0.4])
def test_the_bar_tells_the_time_that_is_left(slower: float) -> None:
    expected = {LOOKING: 15.0, COPYING: 4.0, CHECKING_COPY: 13.0, TAKING: 42.0}
    for said, left in _run({step: slower * n for step, n in expected.items()}, expected):
        assert said <= 3 * left + 10 and left <= 3 * said + 10


def test_one_slow_step_does_not_make_minutes_of_seconds() -> None:
    """The check of the copy took three times as long as expected: for a while the window spoke
    of 19 minutes, with 50 seconds left."""

    expected = {LOOKING: 15.0, COPYING: 5.0, CHECKING_COPY: 5.0, TAKING: 42.0}
    took = {LOOKING: 14.0, COPYING: 4.0, CHECKING_COPY: 15.0, TAKING: 42.0}
    assert max(said for said, _left in _run(took, expected)) < 100


def test_nothing_moves_without_work() -> None:
    clock, told = _Clock(), list[int]()
    steps = Steps(lambda done, _total, _step: told.append(done), 100, {TAKING: 10}, clock=clock)
    steps.begin(TAKING)
    clock.now += 60
    assert told == [0]
