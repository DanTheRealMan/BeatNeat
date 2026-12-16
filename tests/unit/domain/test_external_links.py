"""Trusted external Review link tests."""

from urllib.parse import parse_qs, urlsplit

from beatneat.domain.external_links import build_review_links


def test_review_links_encode_metadata_and_keep_trusted_source() -> None:
    links = build_review_links(
        title="Rock & Roll / Live?",
        artist="AC/DC + Guests",
        source_url="https://musicbrainz.org/release/release-1",
    )

    assert links.source_url == "https://musicbrainz.org/release/release-1"
    musicbrainz_query = parse_qs(urlsplit(links.musicbrainz_search_url).query)
    assert musicbrainz_query == {
        "method": ["indexed"],
        "query": ['recording:"Rock & Roll / Live?" AND artist:"AC/DC + Guests"'],
        "type": ["recording"],
    }
    discogs_query = parse_qs(urlsplit(links.discogs_search_url).query)
    assert discogs_query == {"q": ["AC/DC + Guests Rock & Roll / Live?"], "type": ["all"]}


def test_review_links_drop_untrusted_source_without_losing_safe_searches() -> None:
    links = build_review_links(
        title="Song",
        artist="Artist",
        source_url="https://127.0.0.1/private",
    )

    assert links.source_url is None
    assert links.musicbrainz_search_url.startswith("https://musicbrainz.org/search?")
    assert links.discogs_search_url.startswith("https://www.discogs.com/search/?")
