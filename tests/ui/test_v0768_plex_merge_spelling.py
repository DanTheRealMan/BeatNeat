"""Desktop for 0.7.68: Plex artist items names a merge spelling the two-or-more-agent-matches
rule chose (MusicBrainz name, the item with more tracks) or why it left the artist for review."""

from __future__ import annotations

from beatneat.ui.plex_details import item_details_text


def test_the_plex_artist_details_name_the_chosen_spelling_or_the_review() -> None:
    item = {
        "rating_key": "310777",
        "title": "5th Dimension",
        "class": "duplicate_items",
        "plan": {},
        "merge": {
            "identity_id": "k:5thdimension",
            "canonical": "The 5th Dimension",
            "canonical_source": "musicbrainz_name",
            "mergeable": True,
            "primary_rating_key": "249901",
            "primary_reason_text": "the online agent's match, titled the canonical spelling",
            "duplicate_rating_keys": ["310777"],
        },
    }
    text = item_details_text(item)
    assert "spelling: the agent-matched item whose title is the artist's MusicBrainz name" in text
    most = {**item, "merge": {**item["merge"], "canonical_source": "most_tracks"}}
    assert "holding the most of the artist's tracks" in item_details_text(most)
    review = {
        **item,
        "merge": {
            "identity_id": "k:5thdimension",
            "canonical": None,
            "canonical_source": None,
            "mergeable": False,
            "blockers": [{"code": "identity_needs_decision", "message": "No spelling."}],
            "spelling_review": {
                "code": "musicbrainz_agrees_with_none",
                "message": "The artist's MusicBrainz name matches none of the titles.",
            },
        },
    }
    text = item_details_text(review)
    assert "spelling left for review (musicbrainz agrees with none)" in text
