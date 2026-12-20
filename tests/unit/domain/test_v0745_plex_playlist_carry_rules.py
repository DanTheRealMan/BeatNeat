"""v0.7.45: a moved file's Plex playlist entries are carried to its successor item.

Example (playlists compared with an earlier Plex database backup): writes that renamed files and
one duplicate removal left 21 curated entries pointing at deleted items (a playlist lost "Still",
"Refugee" ...); 8 survived only because Plex relinked the same ``playlistItemID`` to another copy
with the same ``plex://track`` guid (Scandal "The Warrior" -> its FLAC copy).
"""

from __future__ import annotations

from beatneat.domain.plex_playlist_carry import (
    NEIGHBOUR_COUNT,
    PlaylistEntry,
    capture_memberships,
    plan_carry,
)


def entries(*pairs: tuple[int, str]) -> tuple[PlaylistEntry, ...]:
    return tuple(PlaylistEntry(item_id, key) for item_id, key in pairs)


MELLOW = entries((10, "a"), (11, "b"), (335, "64637"), (12, "c"), (13, "d"))


def test_capture_records_position_and_nearest_neighbours_first() -> None:
    (membership,) = capture_memberships(
        playlist_key="143136", playlist_title="Mellow", entries=MELLOW, rating_keys={"64637"}
    )

    assert membership.position == 3
    assert membership.playlist_item_id == 335
    assert membership.before_item_ids == (11, 10)
    assert membership.after_item_ids == (12, 13)
    assert membership.document()["playlist_title"] == "Mellow"


def test_capture_bounds_the_neighbours_and_keeps_every_instance() -> None:
    long = entries(*((index, str(index)) for index in range(1, 31)), (99, "x"), (100, "x"))

    first, second = capture_memberships(
        playlist_key="1", playlist_title="Long", entries=long, rating_keys={"x"}
    )

    assert len(first.before_item_ids) == NEIGHBOUR_COUNT
    assert first.before_item_ids[0] == 30
    assert first.after_item_ids == (100,)
    assert (second.position, second.before_item_ids[0]) == (32, 99)


def test_successor_already_in_the_playlist_is_never_added_twice() -> None:
    (membership,) = capture_memberships(
        playlist_key="1", playlist_title="Mellow", entries=MELLOW, rating_keys={"64637"}
    )
    now = entries((10, "a"), (11, "b"), (12, "c"), (13, "d"), (4518, "275862"))

    plan = plan_carry(membership, now, "275862")

    assert plan.action == "already_present"


def test_entry_relinked_by_plex_to_a_same_guid_copy_is_kept() -> None:
    playlist = entries((67, "29747"), (68, "x"))
    (membership,) = capture_memberships(
        playlist_key="143140",
        playlist_title="One Hit Wonders",
        entries=playlist,
        rating_keys={"29747"},
    )
    now = entries((67, "30314"), (68, "x"))

    plan = plan_carry(membership, now, "281000")

    assert plan.action == "relinked_by_plex"
    assert "30314" in plan.message


def test_stale_entry_still_listed_is_replaced_in_place() -> None:
    (membership,) = capture_memberships(
        playlist_key="1", playlist_title="Mellow", entries=MELLOW, rating_keys={"64637"}
    )

    plan = plan_carry(membership, MELLOW, "275862")

    assert (plan.action, plan.anchor_item_id, plan.remove_item_id) == ("replace_in_place", 335, 335)


def test_removed_entry_is_inserted_after_the_nearest_surviving_earlier_entry() -> None:
    (membership,) = capture_memberships(
        playlist_key="1", playlist_title="Mellow", entries=MELLOW, rating_keys={"64637"}
    )
    # The earlier neighbour 11 moved away in the same batch; 10 still stands.
    now = entries((10, "a"), (12, "c"), (13, "d"))

    plan = plan_carry(membership, now, "275862")

    assert (plan.action, plan.anchor_item_id, plan.move_to_top) == ("insert", 10, False)


def test_without_earlier_survivors_it_goes_before_the_nearest_later_entry() -> None:
    (membership,) = capture_memberships(
        playlist_key="1", playlist_title="Mellow", entries=MELLOW, rating_keys={"64637"}
    )

    middle = plan_carry(membership, entries((50, "z"), (12, "c"), (13, "d")), "275862")
    first = plan_carry(membership, entries((12, "c"), (13, "d")), "275862")

    assert (middle.action, middle.anchor_item_id) == ("insert", 50)
    assert (first.action, first.move_to_top, first.anchor_item_id) == ("insert", True, None)


def test_first_entry_returns_to_the_top_and_lost_context_appends() -> None:
    playlist = entries((35, "43599"), (36, "b"))
    (top,) = capture_memberships(
        playlist_key="1",
        playlist_title="One Hit Wonders",
        entries=playlist,
        rating_keys={"43599"},
    )
    (middle,) = capture_memberships(
        playlist_key="1", playlist_title="Mellow", entries=MELLOW, rating_keys={"64637"}
    )

    assert plan_carry(top, entries((90, "q")), "276491").move_to_top is True
    lost = plan_carry(middle, entries((90, "q")), "275862")
    assert (lost.action, lost.appended, lost.anchor_item_id) == ("insert", True, None)
