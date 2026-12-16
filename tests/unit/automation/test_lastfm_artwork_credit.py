"""Artwork discovery credits are display metadata and never external request targets."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.providers.coverartarchive import CoverArtImage

_ALBUM = "https://www.last.fm/music/Synthetic+Artist/Synthetic+Album"
_HOME = "https://www.last.fm/"


def test_discovery_credits_only_lastfm_and_includes_the_recommendation(tmp_path: Path) -> None:
    image = CoverArtImage(
        image_id=12,
        image_url="https://lastfm.freetls.fastly.net/i/u/600x600/front.jpg",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
        provider_key="lastfm",
        provider_name="Last.fm",
        provider_url=_ALBUM,
    )
    other = replace(
        image,
        image_id=13,
        provider_key="deezer",
        provider_name="Deezer",
        front=False,
        provider_url=None,
    )
    discovery = ArtworkDiscovery(
        release=None,
        candidates=(
            ArtworkCandidate(image=image, thumbnail=None),
            ArtworkCandidate(image=other, thumbnail=None),
        ),
    )
    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as app:
        result = app._artwork_discovery_document(discovery)
    assert "credit" not in result["candidates"][1]
    assert "attribution" not in result["candidates"][1]
    for entry in (result["candidates"][0], result["recommended_candidate"]):
        assert entry["credit"] == {"text": "Data from Last.fm", "url": _ALBUM}
        assert entry["attribution"] == {
            "text": "Powered by AudioScrobbler and Last.fm",
            "url": _HOME,
        }
        assert entry["pin_target"]["image_url"] == image.image_url


@pytest.mark.parametrize(
    "source",
    [
        None,
        "",
        "http://www.last.fm/music/A/B",
        "https://www.last.fm.example.org/music/A/B",
        "https://www.last.fm@evil.test/music/A/B",
        "https://www.last.fm/music/A/B?x=1",
        "https://www.last.fm/music/A/B#part",
        "https://www.last.fm/music/A/%2e%2e",
        "https://www.last.fm/music/A/%0D%0Aevil",
        "https://www.last.fm/music/A/../B",
        'https://www.last.fm/music/A/B" onclick="alert',
        "https://www.last.fm/redirect",
        "https://www.last.fm/music/A/B\\C",
        "https://www.last.fm:444/music/A/B",
        "https://www.last.fm/music/A/B\n",
        "https://www.last.fm/music/A/%ZZ",
    ],
)
def test_untrusted_or_stale_source_gets_only_the_fixed_homepage(source: str | None) -> None:
    from beatneat.providers.lastfm_credit import catalog_link

    assert catalog_link(source) == _HOME
    assert catalog_link(_ALBUM) == _ALBUM
    assert catalog_link("https://www.last.fm/music/AC%2FDC") == "https://www.last.fm/music/AC%2FDC"
