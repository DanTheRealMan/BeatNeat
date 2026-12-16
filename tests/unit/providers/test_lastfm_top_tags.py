"""Synthetic Last.fm payloads can be checked against the existing genre rules offline."""

import pytest

from beatneat.application.genre_style_evidence import review_style_names
from beatneat.domain.genre_hierarchy import GenreHierarchy
from beatneat.domain.genre_policy import GenrePolicy
from beatneat.providers.lastfm_top_tags import LastFmTag, LastFmTopTags, parse_lastfm_top_tags


def test_album_top_tags_use_the_existing_genre_tree_and_rules() -> None:
    payload = {
        "toptags": {
            "@attr": {"artist": "Synthetic Artist", "album": "Synthetic Album"},
            "tag": [
                {"name": "rock", "count": 100},
                {"name": "shoegaze", "count": "86"},
                {"name": "R&B/Soul", "count": 64},
                {"name": "for a rainy day", "count": 50},
                {"name": "Anime", "count": 45},
                {"name": "SHOEGAZE", "count": 30},
            ],
        }
    }
    result = parse_lastfm_top_tags(payload, artist="synthetic artist", album="Synthetic Album")
    assert result == LastFmTopTags(
        tags=(
            LastFmTag("rock", 100),
            LastFmTag("shoegaze", 86),
            LastFmTag("R&B/Soul", 64),
            LastFmTag("for a rainy day", 50),
            LastFmTag("Anime", 45),
        )
    )
    graph = GenreHierarchy(
        {"rock": "Rock", "gaze": "Shoegaze", "soul": "R&B", "anime": "Anime"},
        [("rock", "gaze")],
    )
    names = tuple(tag.name for tag in result.tags)
    review = review_style_names(
        names, ("Rock",), graph, GenrePolicy(), album="Synthetic Album", title=None
    )
    assert [(row.style, row.genre) for row in review] == [
        ("rock", None),
        ("shoegaze", "Shoegaze"),
        ("R&B/Soul", "R&B"),
        ("for a rainy day", None),
        ("Anime", None),
    ]
    single = review_style_names(
        names, ("Rock",), graph, GenrePolicy(values="single"), album="Synthetic Album", title=None
    )
    assert all(row.genre is None for row in single)


def test_artist_top_tags_require_an_unambiguous_payload_shape() -> None:
    payload = {
        "toptags": {
            "@attr": {"artist": "Synthetic Artist"},
            "tag": [
                {"name": "jazz"},
                {"name": "blues", "count": True},
                {"name": "\x00rock"},
                {"name": "x" * 1025},
                {"name": " "},
                False,
            ],
        }
    }
    assert parse_lastfm_top_tags(payload, artist="Synthetic Artist") == LastFmTopTags(
        tags=(LastFmTag("jazz", None), LastFmTag("blues", None))
    )
    assert parse_lastfm_top_tags(payload, artist="Another Artist") is None
    assert (
        parse_lastfm_top_tags(payload, artist="Synthetic Artist", album="Synthetic Album") is None
    )


@pytest.mark.parametrize("code", [6, 10, 11, 16, 26, 29])
def test_provider_errors_expose_only_the_code(code: int) -> None:
    assert parse_lastfm_top_tags(
        {"error": code, "message": "untrusted provider diagnostic"}, artist="Synthetic Artist"
    ) == LastFmTopTags(error_code=code)


def test_tags_are_bounded_and_malformed_responses_are_not_empty_success() -> None:
    attrs = {"artist": "Synthetic Artist"}
    tags = [{"name": f"Style {n}", "count": n} for n in range(150)]
    result = parse_lastfm_top_tags(
        {"toptags": {"@attr": attrs, "tag": tags}}, artist=attrs["artist"]
    )
    assert result is not None
    assert len(result.tags) == 100
    assert parse_lastfm_top_tags(
        {"toptags": {"@attr": attrs, "tag": []}}, artist=attrs["artist"]
    ) == (LastFmTopTags())
    assert (
        parse_lastfm_top_tags({"toptags": {"@attr": attrs, "tag": {}}}, artist=attrs["artist"])
        is None
    )
    assert parse_lastfm_top_tags({"error": True}, artist=attrs["artist"]) is None


def test_lastfm_explains_the_api_limits_without_lifting_either_approval_hold():
    from beatneat.providers import lastfm_top_tags as terms

    assert terms.LASTFM_ARTWORK_WARNING == (
        "Last.fm's API terms (sections 4.1 and 5.1.8) don't allow programs to use its images. "
        "If you switch this on, you do so under your own Last.fm key and account."
    )
    assert terms.LASTFM_API_TERMS_URL == "https://www.last.fm/api/tos"
    for text in (terms.LASTFM_PERSONAL_USE, terms.LASTFM_TAGS_ATTRIBUTION_HOLD):
        assert "your own API key" in text and "active Last.fm Pro account" in text
        assert "personal, non-commercial" in text
    assert not terms.lastfm_tags_attribution_ready()
    assert not terms._PUBLIC_USE_APPROVED
