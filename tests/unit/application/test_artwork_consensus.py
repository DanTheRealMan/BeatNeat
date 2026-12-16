"""Artwork ranking prefers a front cover that another provider independently agrees with."""

from io import BytesIO

from PIL import Image, ImageDraw

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    rank_with_cross_provider_consensus,
)
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage


def _art(pattern: str, size: int) -> bytes:
    image = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(image)
    if pattern == "original":  # dark left block, light right: the 1964 cover stand-in
        draw.rectangle((0, 0, size // 2, size), fill="black")
        draw.ellipse((size // 2, size // 4, size, size * 3 // 4), fill="gray")
    else:  # a different cover: horizontal bands
        for row in range(0, size, max(1, size // 8)):
            draw.rectangle((0, row, size, row + size // 16), fill="black")
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def _candidate(image_id: int, provider: str, pattern: str, size: int, *, front: bool = True):
    return ArtworkCandidate(
        image=CoverArtImage(
            image_id=image_id,
            image_url=f"https://example.invalid/{image_id}.jpg",
            thumbnail_urls=((str(size), f"https://example.invalid/{image_id}-{size}.jpg"),),
            types=("Front",) if front else ("Medium",),
            front=front,
            back=False,
            approved=True,
            comment=None,
            provider_key=provider,  # type: ignore[arg-type]
        ),
        thumbnail=ArtworkImageBytes(
            url=f"https://example.invalid/{image_id}-{size}.jpg",
            content_type="image/jpeg",
            data=_art(pattern, size),
            width=size,
            height=size,
        ),
    )


def test_cross_provider_agreement_beats_a_larger_single_provider_pick() -> None:
    # Supremes: Deezer ranks a later-lineup cover first; Deezer and Apple agree on the original.
    later_lineup = _candidate(1, "deezer", "later", 1000)
    original_deezer = _candidate(2, "deezer", "original", 1000)
    original_apple = _candidate(3, "itunes", "original", 100)

    ranked = rank_with_cross_provider_consensus([later_lineup, original_deezer, original_apple])

    assert ranked[0] is original_deezer
    assert ranked[-1] is later_lineup


def test_agreed_tiny_scan_yields_to_a_larger_copy_of_the_same_cover() -> None:
    # Funky Nassau: CAA 200 px outranked an identical Deezer 1000 px copy.
    tiny_caa = _candidate(10, "coverartarchive", "original", 200)
    large_deezer = _candidate(11, "deezer", "original", 1000)

    assert rank_with_cross_provider_consensus([tiny_caa, large_deezer])[0] is large_deezer


def test_mislabelled_front_without_agreement_loses_to_an_agreed_cover() -> None:
    # Culture Beat: a CAA disc-face scan tagged Front vs a front cover two stores agree on.
    disc_face = _candidate(20, "coverartarchive", "later", 1200)
    deezer = _candidate(21, "deezer", "original", 1000)
    apple = _candidate(22, "itunes", "original", 600)

    assert rank_with_cross_provider_consensus([disc_face, deezer, apple])[0] is deezer


def test_without_agreement_the_established_ranking_is_unchanged() -> None:
    caa = _candidate(30, "coverartarchive", "original", 500)
    deezer = _candidate(31, "deezer", "later", 1000)

    assert rank_with_cross_provider_consensus([deezer, caa]) == [caa, deezer]


def test_agreed_scan_yields_to_a_store_master_of_the_same_design() -> None:
    # Example: a 1200 px CAA scan with a hype sticker agreed with Deezer's clean master.
    stickered_scan = _candidate(50, "coverartarchive", "original", 1200)
    deezer = _candidate(51, "deezer", "original", 1000)
    other_design = _candidate(52, "coverartarchive", "later", 1400)

    ranked = rank_with_cross_provider_consensus([stickered_scan, other_design, deezer])

    assert ranked[0] is deezer
    assert ranked[1] is stickered_scan


def test_the_design_more_providers_agree_on_wins() -> None:
    # Suzanne Vega: a later EP design on Deezer + Apple vs the original on Deezer + Apple + CAA.
    ep_deezer = _candidate(70, "deezer", "later", 1000)
    ep_apple = _candidate(71, "itunes", "later", 100)
    original_deezer = _candidate(80, "deezer", "original", 1000)
    original_apple = _candidate(81, "itunes", "original", 100)
    original_caa = _candidate(82, "coverartarchive", "original", 500)

    ranked = rank_with_cross_provider_consensus(
        [ep_deezer, ep_apple, original_deezer, original_apple, original_caa]
    )

    assert ranked[0] is original_deezer


def test_apple_master_is_not_a_tiny_scan() -> None:
    # Apple previews at 100 px but embeds its full-resolution master (Bossa Nova Hotel).
    caa_scan = _candidate(60, "coverartarchive", "original", 500)
    apple = _candidate(61, "itunes", "original", 100)

    assert rank_with_cross_provider_consensus([caa_scan, apple])[0] is apple


def test_same_provider_duplicates_and_non_front_images_are_not_consensus() -> None:
    caa_front = _candidate(40, "coverartarchive", "later", 600)
    caa_duplicate = _candidate(41, "coverartarchive", "original", 1200)
    discogs_disc = _candidate(42, "discogs", "original", 600, front=False)
    deezer = _candidate(43, "deezer", "later", 1000)

    ranked = rank_with_cross_provider_consensus([deezer, caa_duplicate, discogs_disc, caa_front])

    # caa_front and deezer agree across providers ("later" pattern); duplicates within one
    # provider and a non-front scan do not form consensus.
    assert {ranked[0].image.image_id, ranked[1].image.image_id} == {40, 43}
