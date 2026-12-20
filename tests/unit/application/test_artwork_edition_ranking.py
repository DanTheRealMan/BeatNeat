"""0.7.19: artwork ranking weighs the album's edition before cross-provider agreement.

In an artwork pre-review the reviewer replaced 21 of 287 recommended covers: singles,
deluxe/anniversary/archive editions, reissue banners, obi strips, promo stickers and a 2CD
Christmas edition photo. The regression fixture holds those 287 discovery documents (trimmed)
and the reviewer's choices.

0.7.69 (roadmap 4, setting ``artwork_edition_ranking``, on by default): within one design an entry
titled Remastered/Expanded/Deluxe/Anniversary... ranks below the original edition's copy even
when that copy is a (non-tiny) scan. Reviewers rejected such entries
carrying a "REMASTERED EDITION" banner of the same design (Puff Daddy "No Way Out
(Remastered)"); 17 fixture rows move from an edition-titled Apple master to the
album's own archive cover of the same design. With the setting off the 0.7.19 ranking applies.
"""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkRankingContext,
    is_front_cover,
    rank_with_cross_provider_consensus,
    recommended_artwork_candidate,
)
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage

_FIXTURE = Path(__file__).parent / "data" / "artwork_prereview_tranche18.json"
_OWN_RELEASE = "00000000-0000-4000-8000-000000000001"
_ALBUM_GROUP = "00000000-0000-4000-8000-0000000000aa"

# Replaced picks the edition-aware ranking now recommends exactly as the reviewer chose.
_NOW_REVIEWED = {11, 38, 39, 40, 168, 181, 364, 422, 440, 629, 828}
# Destiny Fulfilled (JP limited edition): the reviewer kept the standard sleeve with its obi;
# the ranking recommends the same standard sleeve scanned without the obi (track 629's choice).
_EQUIVALENT = {628: ("coverartarchive", 36277244844)}
# No front cover was offered (the reviewer found one later or chose a 78 label scan by hand);
# nothing is recommended, as before, so Full Auto skips the cover.
_NO_FRONT = {164, 738, 741}
# Not decidable from discovery metadata: identical titles with different designs (Stylistics
# reissue banner agreed by Apple and an edition scan, Sundazed vs Bell, Memory Makers, Country
# Music Outlaw, a UK "Soul Serenade" scan on the US release) and a changed candidate (Jon Secada).
_UNCHANGED_MISSES = {15, 76, 96, 347, 475, 591}
# Back Stabbers: one agreeing design; the plain "Back Stabbers" Apple entry now precedes the
# reviewed "Back Stabbers (Expanded)" entry of that same design.
_ACCEPTED_CHANGES = {index: ("itunes", 169937819) for index in (406, 407, 409)}


def _fixture_rows() -> list[dict[str, Any]]:
    return list(json.loads(_FIXTURE.read_text(encoding="utf-8"))["rows"])


def _fixture_ranking(
    row: dict[str, Any], *, edition_ranking: bool = False
) -> tuple[str, int] | None:
    candidates: list[ArtworkCandidate] = []
    hashes: dict[int, str] = {}
    agreement: dict[int, int] = {}
    for index, values in enumerate(row["candidates"]):
        (
            provider,
            image_id,
            types,
            front,
            approved,
            width,
            height,
            title,
            release,
            dhash,
            group,
        ) = values
        provider_url = None
        if release == "own":
            provider_url = f"https://coverartarchive.org/release/{_OWN_RELEASE}"
        elif release == "group":
            provider_url = f"https://coverartarchive.org/release-group/{_ALBUM_GROUP}"
        elif release is not None:
            provider_url = f"https://coverartarchive.org/release/{release}"
        candidates.append(
            ArtworkCandidate(
                image=CoverArtImage(
                    image_id=image_id,
                    image_url=f"https://example.invalid/{provider}/{image_id}.jpg",
                    thumbnail_urls=(),
                    types=tuple(types),
                    front=front,
                    back=False,
                    approved=approved,
                    comment=None if title is None else f"Artist · {title}",
                    provider_key=provider,
                    provider_name=provider,
                    provider_url=provider_url,
                ),
                thumbnail=None
                if width is None
                else ArtworkImageBytes(
                    url="https://example.invalid/preview.jpg",
                    content_type="image/jpeg",
                    data=b"",
                    width=width,
                    height=height,
                ),
            )
        )
        if dhash is not None:
            hashes[index] = dhash
        if group is not None:
            agreement[index] = group
    context = ArtworkRankingContext(
        album=row["album"],
        release_id=_OWN_RELEASE if row["matched_release"] else None,
        release_group_id=_ALBUM_GROUP if row["matched_release_group"] else None,
        release_date=row["release_date"],
        original_release_date=row["original_release_date"],
        edition_ranking=edition_ranking,
    )
    ranked = rank_with_cross_provider_consensus(
        candidates, context, agreement=agreement, design_hashes=hashes
    )
    chosen = recommended_artwork_candidate(ranked)
    return None if chosen is None else (chosen.image.provider_key, chosen.image.image_id)


def test_tranche_18_reviewed_covers_regression() -> None:
    rows = _fixture_rows()
    replaced = {row["index"]: row for row in rows if row["replaced"]}
    accepted = [row for row in rows if not row["replaced"]]
    assert len(replaced) == 21
    assert len(accepted) == 264
    assert set(replaced) == _NOW_REVIEWED | set(_EQUIVALENT) | _NO_FRONT | _UNCHANGED_MISSES

    for index, row in replaced.items():
        recommendation = _fixture_ranking(row)
        saved = None if row["saved_pick"] is None else tuple(row["saved_pick"])
        if index in _NOW_REVIEWED:
            assert recommendation == tuple(row["reviewed"]), index
            assert recommendation != saved, index
        elif index in _EQUIVALENT:
            assert recommendation == _EQUIVALENT[index], index
        elif index in _NO_FRONT:
            assert saved is None and recommendation is None, index
        else:
            assert recommendation == saved, index

    unchanged = 0
    for row in accepted:
        recommendation = _fixture_ranking(row)
        expected = _ACCEPTED_CHANGES.get(row["index"], tuple(row["saved_pick"]))
        assert recommendation == expected, row["index"]
        unchanged += recommendation == tuple(row["saved_pick"])
    assert unchanged == 261


# 0.7.69: the rows whose edition-titled Apple master yields to the album's own archive cover of the
# same design (Lean Into It, McCartney, The In Crowd, Confessions, Blizzard of Ozz, We Can't
# Dance, Come Away With Me, 2525, Risque, C'est Chic, Hell's Ditch, I Miss You).
_EDITION_RANKING_CHANGES = {
    36: ("coverartarchive", 3671078204),
    38: ("coverartarchive", 33231310419),
    39: ("coverartarchive", 11322712486),
    40: ("coverartarchive", 11322712486),
    47: ("coverartarchive", 11807711525),
    66: ("coverartarchive", 21521356369),
    158: ("coverartarchive", 23422441958),
    159: ("coverartarchive", 23422441958),
    170: ("coverartarchive", 38921414468),
    174: ("coverartarchive", 38921414468),
    181: ("coverartarchive", 23811938649),
    500: ("coverartarchive", 21908123329),
    685: ("coverartarchive", 11479816051),
    686: ("coverartarchive", 23418309780),
    687: ("coverartarchive", 11479816051),
    894: ("coverartarchive", 21400695285),
    947: ("coverartarchive", 15062822360),
}


def test_tranche_18_with_the_0769_edition_ranking() -> None:
    """Only rows whose recommendation was an edition-titled store master of the archive cover's
    design change; each moves to that archive cover (at least 400 px), nothing else moves."""

    for row in _fixture_rows():
        before = _fixture_ranking(row)
        after = _fixture_ranking(row, edition_ranking=True)
        if row["index"] in _EDITION_RANKING_CHANGES:
            assert before is not None and before[0] == "itunes", row["index"]
            assert after == _EDITION_RANKING_CHANGES[row["index"]], row["index"]
        else:
            assert after == before, row["index"]


# --- Focused rules with real previews (perceptual agreement is computed, not injected) ---


def _art(pattern: str, size: int = 600) -> bytes:
    image = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(image)
    if pattern == "album":
        draw.rectangle((0, 0, size // 2, size), fill="black")
        draw.ellipse((size // 2, size // 4, size, size * 3 // 4), fill="gray")
    elif pattern == "single":
        for row in range(0, size, max(1, size // 8)):
            draw.rectangle((0, row, size, row + size // 16), fill="black")
    else:  # "reissue": a different layout
        draw.rectangle((size // 3, 0, size, size // 3), fill="black")
        draw.rectangle((0, size * 2 // 3, size // 2, size), fill="gray")
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def _candidate(
    image_id: int,
    provider: str,
    pattern: str | None,
    *,
    title: str | None = None,
    types: tuple[str, ...] = ("Front",),
    front: bool | None = None,
    release: str | None = None,
    size: int = 600,
) -> ArtworkCandidate:
    provider_url = None
    if release == "own":
        provider_url = f"https://coverartarchive.org/release/{_OWN_RELEASE}"
    elif release == "group":
        provider_url = f"https://coverartarchive.org/release-group/{_ALBUM_GROUP}"
    elif release is not None:
        provider_url = f"https://coverartarchive.org/release/{release}"
    return ArtworkCandidate(
        image=CoverArtImage(
            image_id=image_id,
            image_url=f"https://example.invalid/{image_id}.jpg",
            thumbnail_urls=((str(size), f"https://example.invalid/{image_id}-t.jpg"),),
            types=types,
            front="Front" in types if front is None else front,
            back="Back" in types,
            approved=True,
            comment=None if title is None else f"Artist · {title}",
            provider_key=provider,  # type: ignore[arg-type]
            provider_name=provider,
            provider_url=provider_url,
        ),
        thumbnail=None
        if pattern is None
        else ArtworkImageBytes(
            url=f"https://example.invalid/{image_id}-t.jpg",
            content_type="image/jpeg",
            data=_art(pattern, size),
            width=size,
            height=size,
        ),
    )


def _context(
    album: str, *, edition_ranking: bool = False, **values: str | None
) -> ArtworkRankingContext:
    return ArtworkRankingContext(
        album=album,
        release_id=values.get("release_id", _OWN_RELEASE),
        release_group_id=values.get("release_group_id", _ALBUM_GROUP),
        release_date=values.get("release_date"),
        original_release_date=values.get("original_release_date"),
        edition_ranking=edition_ranking,
    )


def test_disc_back_booklet_and_obi_scans_are_never_recommended() -> None:
    # Garth Brooks "Sevens": the archive offered only disc, back and booklet scans.
    scans = [
        _candidate(1, "coverartarchive", "album", types=("Medium",), front=True, release="own"),
        _candidate(2, "coverartarchive", "album", types=("Back",), release="own"),
        _candidate(3, "coverartarchive", "album", types=("Booklet",), release="own"),
        _candidate(4, "coverartarchive", "album", types=("Obi",), release="own"),
    ]

    ranked = rank_with_cross_provider_consensus(scans, _context("Sevens"))

    assert not any(is_front_cover(candidate.image) for candidate in ranked)
    assert recommended_artwork_candidate(ranked) is None


def test_non_front_scans_rank_after_every_front_cover() -> None:
    disc = _candidate(1, "coverartarchive", "album", types=("Medium",), release="own", size=1200)
    store = _candidate(2, "deezer", "album", title="Sevens")

    ranked = rank_with_cross_provider_consensus([disc, store], _context("Sevens"))

    assert ranked == [store, disc]


def test_clean_second_front_scan_beats_a_front_with_sticker_or_obi() -> None:
    # Transister (promo sticker) and Destiny Fulfilled (obi): the clean scan is typed Front but
    # not flagged as the release's primary front.
    stickered = _candidate(1, "coverartarchive", "album", types=("Front", "Sticker"), release="own")
    clean = _candidate(2, "coverartarchive", "album", front=False, release="own")
    booklet_front = _candidate(3, "coverartarchive", None, types=("Front", "Booklet"))

    ranked = rank_with_cross_provider_consensus([stickered, clean], _context("Transister"))

    assert recommended_artwork_candidate(ranked) is clean
    assert is_front_cover(booklet_front.image)


def test_agreement_does_not_override_an_edition_or_mismatched_title() -> None:
    # Deezer and Apple agree on a design, but Apple titles it a deluxe edition and Deezer
    # titles a different album; a lone archive cover of the album itself wins.
    deezer = _candidate(1, "deezer", "reissue", title="Greatest Hits Live")
    apple = _candidate(2, "itunes", "reissue", title="The Album (Deluxe Edition)", size=100)
    archive = _candidate(3, "coverartarchive", "album", release="own")

    ranked = rank_with_cross_provider_consensus([deezer, apple, archive], _context("The Album"))

    assert ranked[0] is archive


def test_design_shared_with_a_same_named_single_is_the_single() -> None:
    # Norah Jones: Deezer's unmarked "Come Away With Me" is the single's artwork, as Apple's
    # "- Single" entry shows; the album's remastered Apple entry agrees with the album group.
    deezer_single = _candidate(1, "deezer", "single", title="Come Away With Me", size=1000)
    apple_single = _candidate(2, "itunes", "single", title="Come Away with Me - Single", size=100)
    apple_album = _candidate(3, "itunes", "album", title="Come Away with Me (Remastered)", size=100)
    album_group = _candidate(4, "coverartarchive", "album", release="group", size=1200)

    ranked = rank_with_cross_provider_consensus(
        [deezer_single, apple_single, apple_album, album_group], _context("Come Away With Me")
    )

    assert ranked[0] is apple_album
    assert ranked[1] is album_group
    # 0.7.69: the album's own cover before the "(Remastered)" entry of its design.
    ranked = rank_with_cross_provider_consensus(
        [deezer_single, apple_single, apple_album, album_group],
        _context("Come Away With Me", edition_ranking=True),
    )
    assert ranked[:2] == [album_group, apple_album]


def test_single_taint_needs_the_same_name_and_yields_to_album_evidence() -> None:
    deezer = _candidate(1, "deezer", "album", title="Paranoid", size=1000)
    apple_single = _candidate(2, "itunes", "album", title="Paranoid - Single", size=100)
    album_group = _candidate(3, "coverartarchive", "album", release="group")

    # The album group's own cover shows the same design: it is the album's, not the single's.
    ranked = rank_with_cross_provider_consensus(
        [album_group, apple_single, deezer], _context("Paranoid")
    )

    assert ranked[0] is deezer


def test_unmarked_entry_precedes_an_edition_entry_of_the_same_design() -> None:
    # McCartney: "(Archive Collection Special Edition)" and "(2011 Remaster)" agree with the
    # album group's cover; the less marked entry is recommended, a store master still first.
    archive_edition = _candidate(
        1, "itunes", "album", title="McCartney (Archive Collection Special Edition)", size=100
    )
    remaster = _candidate(2, "itunes", "album", title="McCartney (2011 Remaster)", size=100)
    album_group = _candidate(3, "coverartarchive", "album", release="group", size=1200)

    ranked = rank_with_cross_provider_consensus(
        [album_group, archive_edition, remaster], _context("McCartney")
    )

    assert ranked[:3] == [remaster, archive_edition, album_group]
    # 0.7.69: the original edition's copy first; the less marked entry still before the other.
    ranked = rank_with_cross_provider_consensus(
        [album_group, archive_edition, remaster], _context("McCartney", edition_ranking=True)
    )
    assert ranked[:3] == [album_group, remaster, archive_edition]


def test_edition_titled_store_master_of_the_album_design_still_beats_its_scan() -> None:
    # The reviewer accepted "Lean Into It (Expanded Edition)": same design as the album group.
    expanded = _candidate(1, "itunes", "album", title="Lean Into It (Expanded Edition)", size=100)
    album_group = _candidate(2, "coverartarchive", "album", release="group", size=1200)

    ranked = rank_with_cross_provider_consensus([album_group, expanded], _context("Lean Into It"))

    assert ranked[0] is expanded
    # 0.7.69: the album group's 1200 px cover of that design ranks first; a tiny scan does not.
    on = _context("Lean Into It", edition_ranking=True)
    assert rank_with_cross_provider_consensus([album_group, expanded], on)[0] is album_group
    tiny_group = _candidate(3, "coverartarchive", "album", release="group", size=250)
    assert rank_with_cross_provider_consensus([tiny_group, expanded], on)[0] is expanded


def test_reissued_own_release_yields_to_the_album_group_cover_of_another_design() -> None:
    # 98° and Rising: the matched 1999 Australian release shows a 2CD Christmas edition.
    christmas = _candidate(1, "coverartarchive", "reissue", release="own", size=1200)
    album_group = _candidate(2, "coverartarchive", "album", release="group", size=500)
    context = _context("98° and Rising", release_date="1999", original_release_date="1998")

    assert rank_with_cross_provider_consensus([christmas, album_group], context)[0] is album_group
    # Without a later release date the matched release is the album's own edition.
    original = _context("98° and Rising", release_date="1998", original_release_date="1998")
    assert rank_with_cross_provider_consensus([christmas, album_group], original)[0] is christmas


def test_larger_reissue_scan_of_the_same_sleeve_is_kept() -> None:
    # Ship Ahoy: a 2013 CD scan of the original sleeve beside a 349 px album-group scan.
    reissue_scan = _candidate(1, "coverartarchive", "album", release="own", size=1200)
    album_group = _candidate(2, "coverartarchive", "album", release="group", size=350)
    context = _context("Ship Ahoy", release_date="2013-03-05", original_release_date="1973")

    ranked = rank_with_cross_provider_consensus([album_group, reissue_scan], context)

    assert ranked[0] is reissue_scan


def test_another_editions_cover_yields_to_the_matched_release() -> None:
    # Modes of Transportation: an anniversary deluxe edition's 1200 px cover vs the 1995 own
    # release; Freddy King Sings and The Stylistics likewise.
    deluxe = _candidate(1, "coverartarchive", "reissue", release="7d70177c-deluxe", size=1200)
    own = _candidate(2, "coverartarchive", "album", release="own", size=500)

    ranked = rank_with_cross_provider_consensus(
        [deluxe, own], _context("Modes of Transportation, Volume 1")
    )

    assert ranked[0] is own


def test_album_title_matching_ignores_spacing_punctuation_and_qualifiers() -> None:
    # Apple's "Spys" is the album "S·P·Y·S"; a different album title ranks after it even with a
    # lower (earlier) catalog number.
    other_album = _candidate(1, "itunes", None, title="Spys Live in Concert", size=100)
    spys = _candidate(2, "itunes", None, title="Spys", size=100)
    assert rank_with_cross_provider_consensus([other_album, spys], _context("S·P·Y·S"))[0] is spys

    live = _candidate(3, "deezer", None, title="Live at the Apollo")
    feel_good = _candidate(4, "deezer", None, title="I Got You (I Feel Good)")
    ranked = rank_with_cross_provider_consensus(
        [live, feel_good], _context("I Got You (I Feel Good)")
    )
    assert ranked[0] is feel_good


def test_album_named_with_an_edition_word_is_not_penalized_for_it() -> None:
    edition = _candidate(1, "deezer", None, title="The Limited Edition Sessions")
    other = _candidate(2, "itunes", None, title="The Limited Edition Sessions (Deluxe)")

    ranked = rank_with_cross_provider_consensus(
        [other, edition], _context("The Limited Edition Sessions")
    )

    assert ranked[0] is edition
