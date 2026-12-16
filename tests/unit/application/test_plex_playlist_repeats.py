"""Plex repeat audits bind occurrences to exact playlist item IDs."""

from __future__ import annotations

import pytest

from beatneat.application.plex_integration import PlexPlaylistItem


def _item(entry_id: int, rating_key: str) -> PlexPlaylistItem:
    return PlexPlaylistItem(entry_id, rating_key, None, "Same visible title", "Artist", ())


def test_audit_groups_exact_rating_keys_with_every_position_and_id() -> None:
    from beatneat.application.plex_playlist_repeats import repeat_groups

    entries = (_item(41, "7"), _item(10, "9"), _item(14, "9"), _item(6, "8"), _item(12, "7"))
    assert repeat_groups(entries) == [
        {
            "rating_key": "7",
            "occurrences": [
                {"position": 1, "playlist_item_id": 41},
                {"position": 5, "playlist_item_id": 12},
            ],
        },
        {
            "rating_key": "9",
            "occurrences": [
                {"position": 2, "playlist_item_id": 10},
                {"position": 3, "playlist_item_id": 14},
            ],
        },
    ]
    assert repeat_groups(()) == []


@pytest.mark.parametrize(
    "entries",
    [
        (_item(1, "2"), _item(1, "3")),
        (_item(0, "2"),),
        (_item(1, "track"),),
    ],
)
def test_audit_refuses_entries_without_exact_distinct_ids(
    entries: tuple[PlexPlaylistItem, ...],
) -> None:
    from beatneat.application.plex_playlist_repeats import repeat_groups

    with pytest.raises(ValueError, match="exact"):
        repeat_groups(entries)
