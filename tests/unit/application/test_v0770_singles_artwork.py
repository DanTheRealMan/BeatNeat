"""0.7.70 (roadmap 13): Discogs for singles, EPs and releases before 1970; store graphics marked.

A review of cover holds: of 59 holds, 24 had no front
anywhere, 7 only label scans and 3 only modern store graphics whose linked Discogs release was
never reached; the linked release was asked in 95 of 628 discoveries (only below three covers,
``artwork_include_linked_discogs`` off), and the Discogs master search skips singles. Now:

* a single, an EP or a release before 1970 asks its linked Discogs releases whatever the cover
  count (setting ``artwork_linked_discogs_for_singles``, on; ``linked_discogs_reason``);
* a single's or an EP's own 7-inch, 10-inch, 45 and 78 rpm releases are searched on Discogs
  (``artwork_discogs_single_search``), another act's single of the song left out;
* a store's image of such a release whose design no release image shows is marked
  ``non_original`` "store_graphic".

Fake gateways only; no network.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

import pytest
from PIL import Image, ImageDraw
from tests.unit.application.test_v0765_linked_discogs_artwork import (
    _RELEASE,
    _Archive,
    _Linked,
    _Store,
)

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
    ArtworkRankingContext,
    mark_store_graphics,
)
from beatneat.domain.artwork_edition import single_release_kind
from beatneat.providers.artwork import validate_artwork_bytes
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.discogs import SINGLE_SEARCH_IMAGE_SUFFIX


def _single_release_image(release_id: int, artist: str, title: str) -> CoverArtImage:
    return CoverArtImage(
        image_id=release_id * 100 + SINGLE_SEARCH_IMAGE_SUFFIX,
        image_url=f"https://i.discogs.com/{release_id}/label.jpeg",
        thumbnail_urls=(("150", f"https://i.discogs.com/{release_id}/thumb.jpeg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=f'{artist} · {title} (1960, Vinyl, 7", 45 RPM)',
        provider_key="discogs",
        provider_name="Discogs",
        provider_url=f"https://www.discogs.com/release/{release_id}",
    )


class _Singles:
    provider_name = "Discogs single release"

    def __init__(self, *images: CoverArtImage) -> None:
        self.images = images
        self.asked: list[dict[str, Any]] = []

    def search_single(
        self, *, artist: str, title: str, year: int | None = None
    ) -> tuple[CoverArtImage, ...]:
        self.asked.append({"artist": artist, "title": title, "year": year})
        return self.images


def _service(
    linked: _Linked, singles: _Singles | None = None, *, for_singles: bool = True
) -> ArtworkDiscoveryService:
    return ArtworkDiscoveryService(
        _Archive(),
        None,
        catalog_gateways=(_Store(),),
        linked_release_gateways=(linked,),
        single_release_gateways=() if singles is None else (singles,),
        linked_discogs_for_singles=for_singles,
    )


def _discover(
    service: ArtworkDiscoveryService,
    *,
    album: str = "Let the Little Girl Dance",
    date: str | None = "1960",
    **options: Any,
) -> ArtworkDiscovery:
    return service.discover(
        _RELEASE,
        artist="Billy Bland",
        album=album,
        title="Let the Little Girl Dance",
        context_id="billy-bland",
        load_previews=False,
        release_date=date,
        original_release_date=date,
        **options,
    )


# --- the release kind ------------------------------------------------------------------------


def test_the_release_kind_of_singles_eps_and_early_releases() -> None:
    assert single_release_kind(release_types=("single",)) == "single"
    assert single_release_kind(release_types=("ep", "live")) == "ep"
    assert single_release_kind(album="Paranoid - Single") == "single"
    assert single_release_kind(album="Hits \N{EN DASH} EP") == "ep"
    assert single_release_kind(album="Let It Be", title="Let It Be") == "single"
    # An Album group is never a single, however it is titled; an early one is "pre_1970".
    assert single_release_kind(release_types=("album",), album="Hey Jude", title="Hey Jude") is None
    assert single_release_kind(release_types=("album",), album="Songs", year=1958) == "pre_1970"
    assert single_release_kind(album="Songs", title="A Song", year=1975) is None


# --- linked Discogs releases ------------------------------------------------------------------


def test_a_single_asks_its_linked_discogs_release_whatever_the_cover_count() -> None:
    linked = _Linked()

    discovery = _discover(_service(linked), date="1986", release_types=("single",))

    assert linked.asked == [_RELEASE]
    assert discovery.linked_discogs_reason == "single"
    outcome = next(
        item for item in discovery.source_outcomes if item.source == "Discogs linked release"
    )
    assert "a single under Linked Discogs for singles" in outcome.summary


@pytest.mark.parametrize(
    ("release_types", "album", "date", "reason"),
    [
        (("ep",), "Four Songs", "1999", "ep"),
        (("album",), "An Album", "1962", "pre_1970"),
        ((), "Let the Little Girl Dance", "1960", "single"),
    ],
)
def test_eps_and_releases_before_1970_ask_too(
    release_types: tuple[str, ...], album: str, date: str, reason: str
) -> None:
    linked = _Linked()

    discovery = _discover(_service(linked), album=album, date=date, release_types=release_types)

    assert linked.asked == [_RELEASE]
    assert discovery.linked_discogs_reason == reason


def test_an_album_after_1969_with_enough_covers_does_not_ask() -> None:
    linked = _Linked()

    discovery = _discover(_service(linked), album="An Album", date="1986", release_types=("album",))

    assert linked.asked == []
    assert discovery.linked_discogs_reason is None


def test_the_setting_off_or_an_explicit_false_keeps_the_0765_rule() -> None:
    off = _Linked()
    _discover(_service(off, for_singles=False), release_types=("single",))
    explicit = _Linked()
    discovery = _discover(
        _service(explicit), release_types=("single",), include_linked_discogs=False
    )

    assert off.asked == [] and explicit.asked == []
    assert discovery.linked_discogs_reason is None
    requested = _Linked()
    asked = _discover(
        _service(requested, for_singles=False),
        album="An Album",
        date="1986",
        include_linked_discogs=True,
    )
    assert asked.linked_discogs_reason == "requested"


# --- the single-release search ----------------------------------------------------------------


def test_a_singles_own_45_is_searched_and_another_acts_single_is_left_out() -> None:
    own = _single_release_image(8160036, "Billy Bland", "Let The Little Girl Dance / Busy Busy")
    other = _single_release_image(77, "The Rockets", "Let The Little Girl Dance")
    singles = _Singles(own, other)

    discovery = _discover(_service(_Linked(), singles), release_types=("single",))

    assert singles.asked == [
        {"artist": "Billy Bland", "title": "Let the Little Girl Dance", "year": 1960}
    ]
    offered = {candidate.image.image_id for candidate in discovery.candidates}
    assert own.image_id in offered and other.image_id not in offered
    outcome = next(
        item for item in discovery.source_outcomes if item.source == "Discogs single release"
    )
    assert outcome.state == "succeeded"


def test_an_album_is_not_searched_as_a_single() -> None:
    singles = _Singles(_single_release_image(1, "Billy Bland", "Let The Little Girl Dance"))

    _discover(_service(_Linked(), singles), album="An Album", date="1962", release_types=("album",))

    assert singles.asked == []


# --- store graphics ---------------------------------------------------------------------------


def _png(kind: str) -> bytes:
    image = Image.new("RGB", (96, 96), "white")
    draw = ImageDraw.Draw(image)
    if kind == "sleeve":
        draw.rectangle((0, 0, 48, 96), fill="navy")
        draw.ellipse((48, 24, 96, 72), fill="orange")
    else:
        for row in range(0, 96, 16):
            draw.rectangle((0, row, 96, row + 8), fill="darkgreen")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _candidate(provider_key: str, image_id: int, kind: str) -> ArtworkCandidate:
    url = f"https://example.invalid/{provider_key}/{image_id}.png"
    return ArtworkCandidate(
        image=CoverArtImage(
            image_id=image_id,
            image_url=url,
            thumbnail_urls=(),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment="Billy Bland · Let the Little Girl Dance",
            provider_key=provider_key,  # type: ignore[arg-type]
        ),
        thumbnail=validate_artwork_bytes(
            url=url, content_type="image/png", data=_png(kind), final_url=url
        ),
    )


_EARLY_SINGLE = ArtworkRankingContext(
    album="Let the Little Girl Dance",
    title="Let the Little Girl Dance",
    release_date="1960",
    original_release_date="1960",
)


def test_a_store_graphic_of_an_early_single_is_marked_non_original() -> None:
    sleeve = _candidate("coverartarchive", 1, "sleeve")
    store_master = _candidate("itunes", 2, "sleeve")
    graphic = _candidate("deezer", 3, "graphic")

    marked = mark_store_graphics([sleeve, store_master, graphic], _EARLY_SINGLE)

    assert [candidate.non_original for candidate in marked] == [None, None, "store_graphic"]
    # Without any image of the release itself every store image is a graphic.
    alone = mark_store_graphics([graphic, store_master], _EARLY_SINGLE)
    assert [candidate.non_original for candidate in alone] == ["store_graphic", "store_graphic"]


@pytest.mark.parametrize(
    "context",
    [
        ArtworkRankingContext(album="An Album", title="Song", release_date="1962"),
        ArtworkRankingContext(album="Song", title="Song", release_date="1986"),
        ArtworkRankingContext(
            album="Song", title="Song", release_date="1962", release_types=("album",)
        ),
        None,
    ],
)
def test_other_releases_are_not_marked(context: ArtworkRankingContext | None) -> None:
    graphic = _candidate("deezer", 3, "graphic")

    assert mark_store_graphics([graphic], context)[0].non_original is None


def test_discovery_reports_the_mark_and_still_offers_the_graphic() -> None:
    discovery = _discover(_service(_Linked()), release_types=("single",))

    store = [
        candidate for candidate in discovery.candidates if candidate.image.provider_key == "deezer"
    ]
    assert store and all(candidate.non_original == "store_graphic" for candidate in store)
    linked = [
        candidate for candidate in discovery.candidates if candidate.image.provider_key == "discogs"
    ]
    assert linked and all(candidate.non_original is None for candidate in linked)
