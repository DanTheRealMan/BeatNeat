"""Key compatibility and a reproducible order from measured audio facts."""

from __future__ import annotations

import pytest

from beatneat.domain.playlist_order import CamelotKey, PlaylistOrderFacts, order_playlist


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("G♯ minor", "1A"),
        ("A♭m", "1A"),
        ("Cb major", "1B"),
        ("12b", "12B"),
        ("E#", "7B"),
        ("unknown", None),
        ("13A", None),
        ("C/E", None),
    ],
)
def test_camelot_keys_accept_known_enharmonics_and_refuse_unknown_forms(
    text: str, expected: str | None
) -> None:
    key = CamelotKey.parse(text)
    assert (key.label if key else None) == expected


def test_camelot_compatibility_wraps_and_keeps_side_for_steps() -> None:
    current = CamelotKey(12, "A")
    assert current.compatible(CamelotKey(12, "A"))
    assert current.compatible(CamelotKey(12, "B"))
    assert current.compatible(CamelotKey(1, "A"))
    assert current.compatible(CamelotKey(11, "A"))
    assert not current.compatible(CamelotKey(1, "B"))
    assert not current.compatible(CamelotKey(2, "A"))


def test_order_prefers_smooth_compatible_tracks_and_keeps_incomplete_tail_stable() -> None:
    facts = (
        PlaylistOrderFacts.from_measurements("1A", 120, 0.1),
        PlaylistOrderFacts.from_measurements("12A", 125, None),
        PlaylistOrderFacts.from_measurements("1A", 124, 0.54),
        PlaylistOrderFacts.from_measurements("1B", 121, 0.13),
        PlaylistOrderFacts.from_measurements("12A", 157, 0.11),
        PlaylistOrderFacts.from_measurements("4A", 120, 0.11),
        PlaylistOrderFacts.from_measurements("F#", float("inf"), 0.12),
    )
    order = order_playlist(facts)
    assert order == order_playlist(facts)
    assert order.indices[:2] == (0, 3)
    assert order.indices[-2:] == (1, 6)
    assert sorted(order.indices) == list(range(len(facts)))
    assert order.summary.missing_tracks == 2
    assert order.summary.measured_transitions == 4


def test_bounded_plan_is_the_full_order_prefix_and_summarizes_only_kept_rows() -> None:
    facts = (
        PlaylistOrderFacts.from_measurements("1A", 120, -0.3),
        PlaylistOrderFacts.from_measurements("1A", None, None),
        PlaylistOrderFacts.from_measurements("1B", 122, -0.25),
        PlaylistOrderFacts.from_measurements("1A", 121, -0.29),
        PlaylistOrderFacts.from_measurements("1B", 122, -0.25),
    )
    full = order_playlist(facts)
    prefix = order_playlist(facts, limit=3)
    assert full.indices == (0, 3, 2, 4, 1)
    assert prefix.indices == full.indices[:3]
    assert prefix.summary.compatible_transitions == 2
    assert prefix.summary.missing_tracks == 0
