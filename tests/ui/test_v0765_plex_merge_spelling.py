"""Desktop for 0.7.65: Plex artist items names a merge spelling taken from the only
agent-matched item."""

from __future__ import annotations

from beatneat.ui.plex_details import item_details_text


def test_the_merge_details_name_an_agent_matched_spelling() -> None:
    item = {
        "rating_key": "310777",
        "title": "5th Dimension",
        "class": "duplicate_items",
        "plan": {},
        "merge": {
            "identity_id": "k:5thdimension",
            "canonical": "The 5th Dimension",
            "canonical_source": "agent_matched_item",
            "mergeable": True,
            "primary_rating_key": "249901",
            "primary_reason_text": "the online agent's match, titled the canonical spelling",
            "duplicate_rating_keys": ["310777"],
        },
    }
    text = item_details_text(item)
    assert "Merge of the artist The 5th Dimension:" in text
    assert "spelling: the only agent-matched item's title (the Plex name)" in text
    decided = {**item, "merge": {**item["merge"], "canonical_source": "plex"}}
    assert "agent-matched item's title" not in item_details_text(decided)
