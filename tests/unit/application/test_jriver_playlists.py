"""A removed copy's places in a JRiver static playlist go to the kept copy (0.8.64): the plan."""

from __future__ import annotations

import pytest

from beatneat.application.jriver_playlists import (
    PlaylistChanged,
    apply_changes,
    is_prefix,
    keys_digest,
    plan_changes,
)

OLD, KEPT, OTHER = 10, 20, 30


def test_a_removed_copys_places_go_to_the_kept_copy_at_the_same_positions() -> None:
    keys = [OTHER, OLD, 31, 32]
    changes = plan_changes(keys, {OLD: KEPT})
    assert changes == [(1, OLD, KEPT)]
    assert apply_changes(keys, changes) == [OTHER, KEPT, 31, 32]


def test_a_playlist_never_gets_a_second_copy_of_the_kept_entry() -> None:
    # The playlist holds the kept copy already: the removed copy's place goes.
    keys = [KEPT, OLD, OTHER]
    changes = plan_changes(keys, {OLD: KEPT})
    assert changes == [(1, OLD, None)]
    assert apply_changes(keys, changes) == [KEPT, OTHER]
    # Two places of the removed copy: the first gets the kept copy, the second goes.
    keys = [OLD, OTHER, OLD]
    assert apply_changes(keys, plan_changes(keys, {OLD: KEPT})) == [KEPT, OTHER]
    # Two removed copies of one recording.
    keys = [OLD, 11, OTHER]
    assert apply_changes(keys, plan_changes(keys, {OLD: KEPT, 11: KEPT})) == [KEPT, OTHER]


def test_a_place_whose_kept_copy_is_not_in_jriver_stays() -> None:
    assert plan_changes([OLD, OTHER], {OLD: None}) == []


def test_a_playlist_changed_since_the_plan_is_refused() -> None:
    changes = plan_changes([OTHER, OLD], {OLD: KEPT})
    with pytest.raises(PlaylistChanged):
        apply_changes([OLD, OTHER], changes)
    with pytest.raises(PlaylistChanged):
        apply_changes([OTHER], changes)
    with pytest.raises(PlaylistChanged):
        apply_changes([OTHER, OLD], [(1, OLD, KEPT), (1, OLD, None)])


def test_jriver_reads_every_key_of_a_large_playlist() -> None:
    from beatneat.providers.media_server_jriver import serialized_keys

    assert serialized_keys(b"2;300001;-1" + b";9" * 300_001) == (9,) * 300_001


def test_the_digest_names_the_exact_order() -> None:
    assert keys_digest([1, 2, 3]) == keys_digest([1, 2, 3])
    assert keys_digest([1, 2, 3]) != keys_digest([3, 2, 1])
    assert keys_digest([12, 3]) != keys_digest([1, 23])
    assert len(keys_digest([])) == 64


def test_a_rebuild_cut_off_part_way_is_a_prefix() -> None:
    assert is_prefix([], [1, 2])
    assert is_prefix([1], [1, 2])
    assert is_prefix([1, 2], [1, 2])
    assert not is_prefix([2], [1, 2])
    assert not is_prefix([1, 2, 3], [1, 2])
