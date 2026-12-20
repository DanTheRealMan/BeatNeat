"""0.7.69 (roadmap 4): Apple previews at real size and the edition-aware cover ranking.

Evidence (reviewed cover pins):

* Apple was previewed at artworkUrl100 (100 px) while 3,000 px is embedded: reviewers kept 12 of
  108 Apple recommendations, and 81 replacements were the same design at a larger size.
* explicit/clean: Deezer lists an album's explicit and clean editions as two albums of one title
  (Crazy Town "The Gift of Game" 1206153/1206154, Eve "Scorpion", Eminem "The Eminem Show");
  reviewers picked the edition the release shows, both ways.
* banners/stickers: Apple "No Way Out (Remastered)" carries a REMASTERED EDITION banner on the
  original's design (#256); archive scans with a hype sticker (#145, #467).
* store graphics for pre-1970 singles (#24, #28, #682, #829, #832): the reviewer took the
  release's Discogs label scan.

Synthetic previews; no network.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

from PIL import Image, ImageDraw

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscoveryService,
    ArtworkRankingContext,
    _candidate_preview_urls,
    rank_with_cross_provider_consensus,
    recommended_artwork_candidate,
)
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease

_OWN_RELEASE = "00000000-0000-4000-8000-000000000001"
_ALBUM_GROUP = "00000000-0000-4000-8000-0000000000aa"


def _art(pattern: str, size: int = 600, *, advisory: bool = False, banner: bool = False) -> bytes:
    image = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(image)
    if pattern == "album":
        draw.rectangle((0, 0, size // 2, size), fill="black")
        draw.ellipse((size // 2, size // 4, size, size * 3 // 4), fill="gray")
    elif pattern == "label":
        draw.ellipse((size // 8, size // 8, size * 7 // 8, size * 7 // 8), fill="maroon")
        draw.ellipse((size * 3 // 8, size * 3 // 8, size * 5 // 8, size * 5 // 8), fill="white")
    else:  # "graphic": a modern store design
        for column in range(0, size, max(1, size // 6)):
            draw.rectangle((column, 0, column + size // 12, size), fill="navy")
    if advisory:
        # The Parental Advisory logo: a black box with a white band, bottom right.
        box = (size * 3 // 4, size * 7 // 8, size - 4, size - 4)
        draw.rectangle(box, fill="black")
        draw.rectangle((box[0] + 3, box[1] + 6, box[2] - 3, box[1] + 12), fill="white")
    if banner:
        draw.rectangle((0, 0, size, size // 12), fill="red")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _candidate(
    image_id: int,
    provider: str,
    data: bytes | None,
    *,
    title: str | None = None,
    types: tuple[str, ...] = ("Front",),
    release: str | None = None,
    size: int = 600,
    comment: str | None = None,
    explicitness: str | None = None,
    front: bool | None = None,
) -> ArtworkCandidate:
    provider_url = None
    if release == "own":
        provider_url = f"https://coverartarchive.org/release/{_OWN_RELEASE}"
    elif release == "group":
        provider_url = f"https://coverartarchive.org/release-group/{_ALBUM_GROUP}"
    elif release is not None:
        provider_url = release
    return ArtworkCandidate(
        image=CoverArtImage(
            image_id=image_id,
            image_url=f"https://example.invalid/{image_id}.jpg",
            thumbnail_urls=((str(size), f"https://example.invalid/{image_id}-t.jpg"),),
            types=types,
            front=("Front" in types) if front is None else front,
            back=False,
            approved=True,
            comment=comment if title is None else f"Artist · {title}",
            provider_key=provider,  # type: ignore[arg-type]
            provider_name=provider,
            provider_url=provider_url,
            explicitness=explicitness,  # type: ignore[arg-type]
        ),
        thumbnail=None
        if data is None
        else ArtworkImageBytes(
            url=f"https://example.invalid/{image_id}-t.jpg",
            content_type="image/png",
            data=data,
            width=size,
            height=size,
        ),
    )


def _context(album: str, *, edition_ranking: bool = True, **values: Any) -> ArtworkRankingContext:
    return ArtworkRankingContext(
        album=album,
        release_id=values.get("release_id", _OWN_RELEASE),
        release_group_id=values.get("release_group_id", _ALBUM_GROUP),
        release_date=values.get("release_date"),
        original_release_date=values.get("original_release_date"),
        title=values.get("title"),
        explicitness=values.get("explicitness"),
        edition_ranking=edition_ranking,
    )


# --- Apple previews at real size ------------------------------------------------------------


def test_an_apple_cover_is_previewed_at_600_px_before_its_100_px_thumbnail() -> None:
    image = CoverArtImage(
        image_id=203303461,
        image_url="https://is1-ssl.mzstatic.com/image/thumb/Music125/v4/b8/x.jpg/3000x3000bb.jpg",
        thumbnail_urls=(
            ("100", "https://is1-ssl.mzstatic.com/image/thumb/Music125/v4/b8/x.jpg/100x100bb.jpg"),
            ("600", "https://is1-ssl.mzstatic.com/image/thumb/Music125/v4/b8/x.jpg/600x600bb.jpg"),
        ),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Crazy Town · The Gift of Game",
        provider_key="itunes",
        provider_name="Apple iTunes",
    )

    urls = _candidate_preview_urls(image)

    assert [url.rsplit("/", 1)[-1] for url in urls] == [
        "600x600bb.jpg",
        "100x100bb.jpg",
        "3000x3000bb.jpg",
    ]


class _Archive:
    def release(self, requested: str) -> CoverArtRelease:
        from datetime import UTC, datetime

        return CoverArtRelease(
            release_id=requested,
            images=(),
            retrieved_at=datetime(2026, 10, 12, tzinfo=UTC),
            from_cache=False,
        )


class _Apple:
    provider_name = "Apple iTunes"

    def __init__(self, image: CoverArtImage) -> None:
        self.image = image

    def search(
        self, *, artist: str, album: str | None, title: str | None
    ) -> tuple[CoverArtImage, ...]:
        return (self.image,)


class _Images:
    """An image client that serves each URL's own decoded size (a 600 px rendition at 600)."""

    def __init__(self) -> None:
        self.requested: list[str] = []

    def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
        self.requested.append(url)
        size = 600 if "600x600" in url else 100 if "100x100" in url else 3000
        data = _art("album", size)
        return ArtworkImageBytes(
            url=url, content_type="image/png", data=data, width=size, height=size, final_url=url
        )


def test_discovery_records_the_apple_previews_true_size() -> None:
    thumbnail = "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/a/b/c/100x100bb.jpg"
    apple = CoverArtImage(
        image_id=1,
        image_url=thumbnail.replace("100x100", "3000x3000"),
        thumbnail_urls=(("100", thumbnail), ("600", thumbnail.replace("100x100", "600x600"))),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Artist · Album",
        provider_key="itunes",
        provider_name="Apple iTunes",
    )
    images = _Images()
    service = ArtworkDiscoveryService(
        _Archive(),
        None,
        catalog_gateways=(_Apple(apple),),
        provider_image_clients={"itunes": images},
    )

    discovery = service.discover(None, artist="Artist", album="Album", context_id="apple")

    assert images.requested[0].endswith("/600x600bb.jpg")
    (candidate,) = discovery.candidates
    assert candidate.thumbnail is not None
    assert (candidate.thumbnail.width, candidate.thumbnail.height) == (600, 600)


def test_a_real_size_apple_preview_beats_a_small_archive_scan_of_its_design() -> None:
    apple = _candidate(1, "itunes", _art("album", 600), title="Album", size=600)
    scan = _candidate(2, "coverartarchive", _art("album", 300), release="own", size=300)

    ranked = rank_with_cross_provider_consensus([scan, apple], _context("Album"))

    assert ranked[0] is apple


# --- explicit and clean editions ------------------------------------------------------------


def _twins(*, explicit_first: bool = True) -> list[ArtworkCandidate]:
    explicit = _candidate(
        1206153,
        "deezer",
        _art("album", advisory=True),
        title="The Gift Of Game",
        explicitness="explicit",
    )
    clean = _candidate(
        1206154,
        "deezer",
        _art("album"),
        title="The Gift Of Game",
        explicitness="not_explicit",
    )
    return [explicit, clean] if explicit_first else [clean, explicit]


def test_the_edition_the_candidate_names_ranks_first() -> None:
    explicit, clean = _twins()

    for order in ([explicit, clean], [clean, explicit]):
        named_clean = rank_with_cross_provider_consensus(
            list(order), _context("The Gift of Game", explicitness="clean")
        )
        assert named_clean[0] is clean
        named_explicit = rank_with_cross_provider_consensus(
            list(order), _context("The Gift of Game", explicitness="explicit")
        )
        assert named_explicit[0] is explicit


def test_the_release_front_decides_when_nothing_names_the_edition() -> None:
    explicit, clean = _twins()
    front_with_logo = _candidate(9, "coverartarchive", _art("album", advisory=True), release="own")
    front_without = _candidate(9, "coverartarchive", _art("album"), release="own")

    shown = rank_with_cross_provider_consensus(
        [clean, explicit, front_with_logo], _context("The Gift of Game")
    )
    assert shown.index(explicit) < shown.index(clean)
    not_shown = rank_with_cross_provider_consensus(
        [explicit, clean, front_without], _context("The Gift of Game")
    )
    assert not_shown.index(clean) < not_shown.index(explicit)


def test_without_a_signal_neither_edition_moves() -> None:
    explicit, clean = _twins()
    other = _candidate(9, "coverartarchive", None, release="own")

    for order in ([explicit, clean, other], [clean, explicit, other]):
        on = rank_with_cross_provider_consensus(list(order), _context("The Gift of Game"))
        off = rank_with_cross_provider_consensus(
            list(order), _context("The Gift of Game", edition_ranking=False)
        )
        assert on == off


def test_apple_cleaned_yields_to_the_explicit_edition_the_candidate_names() -> None:
    cleaned = _candidate(1, "itunes", _art("album"), title="Scorpion", explicitness="clean")
    explicit = _candidate(
        2, "itunes", _art("album", advisory=True), title="Scorpion", explicitness="explicit"
    )

    ranked = rank_with_cross_provider_consensus(
        [cleaned, explicit], _context("Scorpion", explicitness="explicit")
    )

    assert ranked[0] is explicit


def test_an_album_with_one_edition_is_never_moved() -> None:
    explicit = _candidate(
        1, "deezer", _art("album", advisory=True), title="Hood Rich", explicitness="explicit"
    )
    scan = _candidate(2, "coverartarchive", _art("graphic"), release="own")

    on = rank_with_cross_provider_consensus(
        [explicit, scan], _context("Hood Rich", explicitness="clean")
    )
    off = rank_with_cross_provider_consensus(
        [explicit, scan], _context("Hood Rich", explicitness="clean", edition_ranking=False)
    )

    assert on == off


# --- banners, stickers and edition titles ---------------------------------------------------


def test_an_edition_titled_master_with_a_banner_yields_to_the_original_front() -> None:
    # Example: Puff Daddy & The Family "No Way Out (Remastered)" (Apple) carries a
    # REMASTERED EDITION banner on the original design; the reviewer took the archive's 1200 px.
    remastered = _candidate(
        1, "itunes", _art("album", banner=True), title="No Way Out (Remastered)", size=600
    )
    original = _candidate(2, "coverartarchive", _art("album", 1200), release="own", size=1200)

    on = rank_with_cross_provider_consensus([remastered, original], _context("No Way Out"))
    off = rank_with_cross_provider_consensus(
        [remastered, original], _context("No Way Out", edition_ranking=False)
    )

    assert recommended_artwork_candidate(on) is original
    assert recommended_artwork_candidate(off) is remastered


def test_an_unmarked_store_master_still_beats_the_scan_of_its_design() -> None:
    master = _candidate(1, "deezer", _art("album", 1000), title="No Way Out", size=1000)
    original = _candidate(2, "coverartarchive", _art("album", 1200), release="own", size=1200)

    ranked = rank_with_cross_provider_consensus([original, master], _context("No Way Out"))

    assert ranked[0] is master


def test_a_scan_whose_comment_names_a_sticker_ranks_below_a_clean_scan() -> None:
    stickered = _candidate(
        1, "coverartarchive", _art("album"), release="own", comment="front with hype sticker"
    )
    clean = _candidate(2, "coverartarchive", _art("album"), release="own", front=False)

    on = rank_with_cross_provider_consensus([stickered, clean], _context("Hickory Holler"))
    off = rank_with_cross_provider_consensus(
        [stickered, clean], _context("Hickory Holler", edition_ranking=False)
    )

    assert recommended_artwork_candidate(on) is clean
    assert recommended_artwork_candidate(off) is stickered


def test_a_comment_without_a_sticker_is_not_penalized() -> None:
    without = _candidate(
        1, "coverartarchive", _art("album"), release="own", comment="front, without obi"
    )
    other = _candidate(2, "coverartarchive", _art("album"), release="own", front=False)

    ranked = rank_with_cross_provider_consensus([other, without], _context("Album"))

    assert recommended_artwork_candidate(ranked) is without


# --- store graphics of pre-1970 singles -------------------------------------------------------


def _single_context(year: str = "1958", **values: Any) -> ArtworkRankingContext:
    return _context(
        "Let the Little Girl Dance",
        title="Let the Little Girl Dance",
        release_date=year,
        original_release_date=year,
        **values,
    )


def test_a_pre_1970_singles_store_graphic_yields_to_the_releases_label_image() -> None:
    graphic = _candidate(
        1, "deezer", _art("graphic", 1000), title="Let the Little Girl Dance", size=1000
    )
    label = _candidate(
        2,
        "discogs",
        _art("label"),
        title="Let the Little Girl Dance",
        release="https://www.discogs.com/release/8160036",
    )

    on = rank_with_cross_provider_consensus([graphic, label], _single_context())
    off = rank_with_cross_provider_consensus(
        [graphic, label], _single_context(edition_ranking=False)
    )

    assert recommended_artwork_candidate(on) is label
    assert recommended_artwork_candidate(off) is graphic


def test_a_store_master_of_the_singles_own_sleeve_keeps_its_rank() -> None:
    sleeve_master = _candidate(
        1, "deezer", _art("album", 1000), title="Let the Little Girl Dance", size=1000
    )
    sleeve_scan = _candidate(2, "coverartarchive", _art("album"), release="own")

    ranked = rank_with_cross_provider_consensus([sleeve_scan, sleeve_master], _single_context())

    assert ranked[0] is sleeve_master


def test_a_later_single_or_an_album_keeps_the_0768_ranking() -> None:
    graphic = _candidate(
        1, "deezer", _art("graphic", 1000), title="Let the Little Girl Dance", size=1000
    )
    label = _candidate(
        2,
        "discogs",
        _art("label"),
        title="Let the Little Girl Dance",
        release="https://www.discogs.com/release/8160036",
    )

    later = rank_with_cross_provider_consensus([graphic, label], _single_context(year="1975"))
    assert recommended_artwork_candidate(later) is graphic
    album = rank_with_cross_provider_consensus(
        [graphic, label],
        _context("Greatest Hits", title="Let the Little Girl Dance", release_date="1958"),
    )
    assert recommended_artwork_candidate(album) is not label
