"""v0.7.30: artwork discovery searches the providers for a reviewer-supplied album.

``review.approve_values`` records the reviewer's values as a ``manual-values`` candidate. When
research never proposed the album (no researched candidate carries it, so no release is
attached), artwork discovery searched the catalogs with the song title as a fallback and offered
only the file's current folder or Plex image, so the file kept its old compilation cover.
Examples (written with approve_values):

* The Kings "This Beat Goes On / Switchin' To Glide" -> "The Kings Are Here" (1980): only "The
  Kings Are Here and More" CD covers were offered. MusicBrainz group 950c1bba lists the 2000 CD,
  an undated US CD and the 1980 Canadian LP (643c66b4), in that order, and deep search stopped
  after the first two filled its cover slots.
* Lulu "The Man With The Golden Gun" -> John Barry's 1974 soundtrack (album artist John Barry).
* The Juliana Hatfield 3 "Spin The Bottle" -> "Become What You Are" (1993): zero options.
* Page & Plant "Gallows Pole" -> "No Quarter" (1994): MusicBrainz credits "Jimmy Page & Robert
  Plant" and titles the album "No Quarter: Jimmy Page & Robert Plant Unledded" on Discogs.
* Sandy Posey -> "I Take It Back" (1967): Discogs' master is 'Sandy Posey Featuring "I Take It
  Back"'; MusicBrainz has only the single.
* The Hollies -> "He Ain't Heavy, He's My Brother" (1969 US LP): only the UK single's label.

Provider answers here are synthetic but shaped like the sandbox answers; nothing is contacted.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
    ArtworkRankingContext,
    artwork_names_another_act,
    find_reviewer_album_editions,
    rank_with_cross_provider_consensus,
    recommended_artwork_candidate,
    reviewer_album_groups,
    reviewer_album_original_editions,
)
from beatneat.application.proposal_quality import credits_name_same_act
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.domain.album_title import (
    album_title_keys,
    album_titles_match,
    ascii_quotes,
    main_album_title,
)
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease
from beatneat.providers.musicbrainz import MusicBrainzAlbumSearchHit, MusicBrainzDatedRelease

_NOW = datetime(2026, 9, 30, tzinfo=UTC)
_APOSTROPHE = chr(0x2019)
_KINGS_GROUP = "950c1bba-2855-3901-861a-82e5b5951f58"
_KINGS_1980 = "643c66b4-e90b-4f42-b44b-2814c83e19af"
_KINGS_2000_CD = "05257676-8a40-443f-9ca7-2e98f9a5458b"
_KINGS_US_CD = "2a97fe41-c883-4a57-a610-463de5154d03"
_GOLDEN_GUN_GROUP = "78415e6f-a8b6-3207-9820-f970d1303c14"
_GOLDEN_GUN_1974 = "0a8c2f4e-1111-4222-8333-944455556666"
_NO_QUARTER_GROUP = "96223279-d70a-3e8b-be19-3cddd9a772a8"
_NO_QUARTER_1994 = "1b9db8c9-a52a-410c-9db4-ea6fd467d182"
_HOLLIES_SINGLE_GROUP = "3c4d5e6f-1111-4222-8333-944455557777"
_HOLLIES_SINGLE_1969 = "62db3e8d-1596-48d0-9b58-f5fe17438c7d"


def _archive(release_id: str, image_id: int, *types: str) -> CoverArtImage:
    return CoverArtImage(
        image_id=image_id,
        image_url=f"https://coverartarchive.org/release/{release_id}/{image_id}.jpg",
        thumbnail_urls=(
            ("500", f"https://coverartarchive.org/release/{release_id}/{image_id}-500.jpg"),
        ),
        types=types or ("Front",),
        front="Front" in (types or ("Front",)),
        back="Back" in types,
        approved=True,
        comment=None,
        provider_url=f"https://coverartarchive.org/release/{release_id}",
    )


def _catalog(provider: str, image_id: int, artist: str, album: str) -> CoverArtImage:
    host = {
        "itunes": "https://is1-ssl.mzstatic.com/image/thumb/Music",
        "deezer": "https://cdn-images.dzcdn.net/images/cover",
    }[provider]
    return CoverArtImage(
        image_id=image_id,
        image_url=f"{host}/{image_id}/1000x1000.jpg",
        thumbnail_urls=(("1000", f"{host}/{image_id}/1000x1000.jpg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=f"{artist} · {album}",
        provider_key=provider,  # type: ignore[arg-type]
        provider_name={"itunes": "Apple iTunes", "deezer": "Deezer album"}[provider],
        provider_url=f"https://example.invalid/{provider}/{image_id}",
    )


def _master(master_id: int, artist: str, album: str) -> CoverArtImage:
    return CoverArtImage(
        image_id=master_id * 100 + 99,
        image_url=f"https://i.discogs.com/{master_id}/master.jpeg",
        thumbnail_urls=(("150", f"https://i.discogs.com/{master_id}/master-150.jpeg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=f"{artist} · {album}",
        provider_key="discogs",
        provider_name="Discogs",
        provider_url=f"https://www.discogs.com/master/{master_id}",
    )


def _hit(
    group_id: str,
    title: str,
    credit: str,
    date: str | None,
    primary: str | None = "Album",
    *secondary: str,
) -> MusicBrainzAlbumSearchHit:
    return MusicBrainzAlbumSearchHit(group_id, title, credit, date, primary, secondary)


def _release(
    release_id: str, title: str, date: str | None, *, front: bool | None = True
) -> MusicBrainzDatedRelease:
    return MusicBrainzDatedRelease(release_id, title, date, "XX", front)


_KINGS_HIT = _hit(_KINGS_GROUP, "The Kings Are Here", "The Kings", "1980")
# The browse order production read: the 2000 CD, an undated US CD, then the 1980 LP.
_KINGS_RELEASES = (
    _release(_KINGS_2000_CD, "The Kings Are Here and More", "2000-09-19"),
    _release(_KINGS_US_CD, "The Kings Are Here and More", None),
    _release(_KINGS_1980, "The Kings Are Here", "1980"),
)
_KINGS_LP_FRONT = _archive(_KINGS_1980, 14292505268)
_KINGS_CD_FRONT = _archive(_KINGS_2000_CD, 13894543318)


class _Archive:
    def __init__(self, images: dict[str, tuple[CoverArtImage, ...]]) -> None:
        self._images = images
        self.calls: list[str] = []

    def release(self, release_id: str) -> CoverArtRelease:
        self.calls.append(release_id)
        return CoverArtRelease(release_id, self._images.get(release_id, ()), _NOW, False)


class _AlbumGroups:
    """The MusicBrainz gateway's 0.7.30 album search and dated-release browse."""

    provider_name = "MusicBrainz release-group editions"

    def __init__(
        self,
        hits: dict[tuple[str, str | None], tuple[MusicBrainzAlbumSearchHit, ...]],
        releases: dict[str, tuple[MusicBrainzDatedRelease, ...]],
    ) -> None:
        self._hits = hits
        self._releases = releases
        self.searches: list[tuple[str, str | None, int]] = []
        self.browsed: list[str] = []
        self.legacy_searches: list[tuple[str, str]] = []

    def search_album_release_groups(
        self, *, album: str, artist: str | None = None, limit: int = 5
    ) -> tuple[MusicBrainzAlbumSearchHit, ...]:
        self.searches.append((album, artist, limit))
        return self._hits.get((album, artist), ())

    def release_group_dated_releases(self, release_group_id: str) -> Any:
        self.browsed.append(release_group_id)
        return self._releases.get(release_group_id, ())

    def search_release_group_ids(self, *, artist: str, album: str, limit: int) -> Any:
        self.legacy_searches.append((artist, album))
        return ()

    def release_ids(self, release_group_id: str, *, limit: int) -> Any:
        return ()


class _Catalog:
    """A catalog with the 0.7.30 album search; ``search`` (song fallback) must not run."""

    def __init__(self, name: str, images: tuple[CoverArtImage, ...]) -> None:
        self.provider_name = name
        self._images = images
        self.album_searches: list[tuple[str, str]] = []
        self.searches: list[tuple[str, str | None, str | None]] = []

    def search(self, *, artist: str, album: str | None, title: str | None) -> Any:
        self.searches.append((artist, album, title))
        return self._images

    def search_album(self, *, artist: str, album: str) -> Any:
        self.album_searches.append((artist, album))
        return self._images


class _GroupCover:
    provider_name = "Cover Art Archive album"

    def __init__(self, images: dict[str, tuple[CoverArtImage, ...]]) -> None:
        self._images = images
        self.calls: list[str] = []

    def release_group_artwork(self, release_group_id: str) -> tuple[CoverArtImage, ...]:
        self.calls.append(release_group_id)
        return self._images.get(release_group_id, ())


class _Masters:
    provider_name = "Discogs album master"

    def __init__(self, images: tuple[CoverArtImage, ...]) -> None:
        self._images = images
        self.calls: list[tuple[str, str, int | None]] = []

    def search_album(self, *, artist: str, album: str, year: int | None = None) -> Any:
        self.calls.append((artist, album, year))
        return self._images


@dataclass
class _Setup:
    service: ArtworkDiscoveryService
    archive: _Archive
    groups: _AlbumGroups
    apple: _Catalog
    deezer: _Catalog
    group_cover: _GroupCover
    masters: _Masters


def _setup(
    *,
    hits: dict[tuple[str, str | None], tuple[MusicBrainzAlbumSearchHit, ...]] | None = None,
    releases: dict[str, tuple[MusicBrainzDatedRelease, ...]] | None = None,
    archive: dict[str, tuple[CoverArtImage, ...]] | None = None,
    apple: tuple[CoverArtImage, ...] = (),
    deezer: tuple[CoverArtImage, ...] = (),
    group_covers: dict[str, tuple[CoverArtImage, ...]] | None = None,
    masters: tuple[CoverArtImage, ...] = (),
) -> _Setup:
    archive_gateway = _Archive(archive or {})
    album_groups = _AlbumGroups(hits or {}, releases or {})
    apple_catalog = _Catalog("Apple iTunes", apple)
    deezer_catalog = _Catalog("Deezer album", deezer)
    group_cover = _GroupCover(group_covers or {})
    master_gateway = _Masters(masters)
    service = ArtworkDiscoveryService(
        archive_gateway,
        None,
        catalog_gateways=(apple_catalog, deezer_catalog),  # type: ignore[arg-type]
        release_group_cover_gateways=(group_cover,),
        release_group_gateway=album_groups,  # type: ignore[arg-type]
        album_master_gateways=(master_gateway,),  # type: ignore[arg-type]
    )
    return _Setup(
        service,
        archive_gateway,
        album_groups,
        apple_catalog,
        deezer_catalog,
        group_cover,
        master_gateway,
    )


def _reviewer(setup: _Setup, artist: str, album: str, year: str, **kwargs: Any) -> Any:
    return setup.service.discover(
        None,
        artist=artist,
        album=album,
        title=kwargs.pop("title", "Song"),
        context_id="manual-values-candidate",
        release_date=year,
        original_release_date=year,
        reviewer_album=True,
        load_previews=False,
        **kwargs,
    )


# ---- album titles ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("provider_title", "album", "same"),
    [
        ("The Kings Are Here", "The Kings Are Here", True),
        ("The Kings Are Here and More", "The Kings Are Here", False),
        (
            "The Man With The Golden Gun (Original Motion Picture Soundtrack)",
            "The Man With the Golden Gun",
            True,
        ),
        ("No Quarter: Jimmy Page & Robert Plant Unledded", "No Quarter", True),
        ("No Quarter - Unledded", "No Quarter", True),
        ("No Quarter Unledded", "No Quarter", False),
        ("Aladdin", "Aladdin: Original Motion Picture Soundtrack", True),
        ('Sandy Posey Featuring "I Take It Back"', "I Take It Back", True),
        ("I Take It Back / The Boy I Love", "I Take It Back", False),
        ("Greatest Hits: Volume 2", "Greatest Hits", False),
        ("Golden Grass (Their Greatest Hits)", "Golden Grass", True),
        (
            "He Ain't Heavy, He's My Brother",
            f"He Ain{_APOSTROPHE}t Heavy, He{_APOSTROPHE}s My Brother",
            True,
        ),
        ("Paranoid - Single", "Paranoid", True),
    ],
)
def test_album_titles_match_by_title_qualifier_subtitle_or_featured_hit(
    provider_title: str, album: str, same: bool
) -> None:
    assert album_titles_match(provider_title, album) is same
    assert album_titles_match(album, provider_title) is same


def test_main_title_and_keys() -> None:
    assert main_album_title("No Quarter: Jimmy Page & Robert Plant Unledded") == "No Quarter"
    assert main_album_title("Greatest Hits: Vol. 2") is None
    assert main_album_title("The Kings Are Here") is None
    assert album_title_keys(None) == frozenset()
    assert album_title_keys("The Kings Are Here") == frozenset({"kingsarehere"})
    assert ascii_quotes(f"He Ain{_APOSTROPHE}t") == "He Ain't"


# ---- the album group ------------------------------------------------------------------------


def test_a_duo_credited_by_surnames_is_the_same_act() -> None:
    """The v0.7.24 guard already treated "Page & Plant" as "Jimmy Page & Robert Plant"; the
    cover was missing because no search matched the album (MusicBrainz's credit and Discogs'
    title differ from the reviewer's), not because of the guard."""

    assert credits_name_same_act("Jimmy Page & Robert Plant", "Page & Plant")
    no_quarter = _catalog(
        "itunes", 418819725, "Jimmy Page & Robert Plant", "No Quarter (2004 Reissue Version)"
    )
    assert not artwork_names_another_act(no_quarter, "Page & Plant", album="No Quarter")
    master = _master(90611, "Jimmy Page & Robert Plant", "No Quarter")
    assert not artwork_names_another_act(master, "Page & Plant", album="No Quarter")


def test_a_discogs_album_master_is_searched_by_title_so_it_can_name_another_act() -> None:
    master = _master(1, "Taylor Festival Choir", "Sing We Now of Christmas")
    assert artwork_names_another_act(
        master, "Harry Simeone Chorale", album="Sing We Now of Christmas"
    )
    linked = CoverArtImage(
        image_id=100,
        image_url="https://i.discogs.com/1/cover.jpeg",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Taylor Festival Choir · Sing We Now of Christmas",
        provider_key="discogs",
        provider_name="Discogs",
        provider_url="https://www.discogs.com/release/1",
    )
    assert not artwork_names_another_act(
        linked, "Harry Simeone Chorale", album="Sing We Now of Christmas"
    )


def test_the_acts_album_group_of_the_nearest_year_is_chosen() -> None:
    hits = (
        _hit(
            "a" * 8 + "-1111-4222-8333-944455556666", "No Quarter", "The Poodles", "2010", "Album"
        ),
        _hit(_NO_QUARTER_GROUP, "No Quarter", "Jimmy Page & Robert Plant", "1994-11-07"),
        _hit("b" * 8 + "-1111-4222-8333-944455556666", "No Quarter", "Led Zeppelin", "2012"),
        _hit("c" * 8 + "-1111-4222-8333-944455556666", "No Quarter Unledded", "Jimmy Page", "2004"),
    )

    matched = reviewer_album_groups(hits, album="No Quarter", acts=("Page & Plant",), year=1994)

    assert [hit.release_group_id for hit in matched] == [_NO_QUARTER_GROUP]


def test_an_album_group_outranks_a_single_and_a_later_album_is_another() -> None:
    single = _hit(
        "d" * 8 + "-1111-4222-8333-944455556666", "I Take It Back", "Sandy Posey", "1967", "Single"
    )
    album = _hit("e" * 8 + "-1111-4222-8333-944455556666", "I Take It Back", "Sandy Posey", "1967")
    later = _hit("f" * 8 + "-1111-4222-8333-944455556666", "I Take It Back", "Sandy Posey", "1992")

    assert reviewer_album_groups(
        (single, album), album="I Take It Back", acts=("Sandy Posey",), year=1967
    ) == (album,)
    # Only a single: it is the reviewer's album (the singles policy), at least for now.
    assert reviewer_album_groups(
        (single,), album="I Take It Back", acts=("Sandy Posey",), year=1967
    ) == (single,)
    # A group first released 25 years after the reviewer's year is another album of the title.
    assert (
        reviewer_album_groups((later,), album="I Take It Back", acts=("Sandy Posey",), year=1967)
        == ()
    )


def test_another_acts_compilation_is_not_the_acts_album_unless_a_soundtrack() -> None:
    choir = _hit(
        "4461bb74-bfe8-4bf1-aabc-338d49c03cec",
        "Sing We Now of Christmas",
        "Lawrence Children's Choir",
        None,
        "Album",
        "Compilation",
    )
    assert (
        reviewer_album_groups(
            (choir,),
            album="Sing We Now of Christmas",
            acts=("Harry Simeone Chorale",),
            year=1958,
        )
        == ()
    )
    aladdin = _hit("12345678-1111-4222-8333-944455556666", "Aladdin", "Alan Menken", "1992")
    assert reviewer_album_groups(
        (aladdin,),
        album="Aladdin: Original Motion Picture Soundtrack",
        acts=("Peabo Bryson & Regina Belle",),
        year=1992,
    ) == (aladdin,)
    assert reviewer_album_groups(
        (aladdin,), album="Aladdin", acts=("Various Artists",), year=1992
    ) == (aladdin,)


def test_an_alias_of_the_act_matches_the_group() -> None:
    hit = _hit("12345678-2222-4222-8333-944455556666", "First Love", "宇多田ヒカル", "1999")

    assert (
        reviewer_album_groups((hit,), album="First Love", acts=("Hikaru Utada",), year=1999) == ()
    )
    assert reviewer_album_groups(
        (hit,),
        album="First Love",
        acts=("Hikaru Utada",),
        year=1999,
        aliases_match=lambda credit, act: (credit, act) == ("宇多田ヒカル", "Hikaru Utada"),
    ) == (hit,)


def test_the_original_editions_are_the_earliest_dated_and_titled_as_the_album() -> None:
    originals = reviewer_album_original_editions(
        _KINGS_RELEASES, album="The Kings Are Here", group_title="The Kings Are Here"
    )

    assert [release.release_id for release in originals] == [_KINGS_1980]
    # Without an edition titled as the album, every dated edition counts.
    retitled = reviewer_album_original_editions(
        _KINGS_RELEASES[:2], album="The Kings Are Here", group_title="The Kings Are Here"
    )
    assert [release.release_id for release in retitled] == [_KINGS_2000_CD]
    assert (
        reviewer_album_original_editions(
            (_KINGS_RELEASES[1],), album="The Kings Are Here", group_title="The Kings Are Here"
        )
        == ()
    )


def test_find_editions_reads_only_original_fronts() -> None:
    archive = _Archive(
        {
            _KINGS_1980: (
                _KINGS_LP_FRONT,
                _archive(_KINGS_1980, 2, "Back"),
                _archive(_KINGS_1980, 3, "Front", "Sticker"),
            ),
            _KINGS_2000_CD: (_KINGS_CD_FRONT,),
        }
    )
    groups = _AlbumGroups(
        {("The Kings Are Here", "The Kings"): (_KINGS_HIT,)}, {_KINGS_GROUP: _KINGS_RELEASES}
    )

    editions = find_reviewer_album_editions(
        groups,  # type: ignore[arg-type]
        archive,
        album="The Kings Are Here",
        artist="The Kings",
        acts=("The Kings", "The Kings"),
        year=1980,
    )

    assert groups.searches == [("The Kings Are Here", "The Kings", 5)]
    assert archive.calls == [_KINGS_1980]
    assert editions.release_group_ids == (_KINGS_GROUP,)
    assert editions.original_release_ids == (_KINGS_1980,)
    assert editions.album_group is True
    assert {image.image_id for image in editions.images} == {14292505268, 3}
    assert {image.provider_url for image in editions.images} == {
        f"https://coverartarchive.org/release/{_KINGS_1980}"
    }


def test_find_editions_searches_the_title_alone_after_the_artist() -> None:
    groups = _AlbumGroups(
        {
            ("No Quarter", None): (
                _hit(_NO_QUARTER_GROUP, "No Quarter", "Jimmy Page & Robert Plant", "1994-11-07"),
            )
        },
        {_NO_QUARTER_GROUP: (_release(_NO_QUARTER_1994, "No Quarter", "1994-11-07", front=False),)},
    )
    archive = _Archive({})

    editions = find_reviewer_album_editions(
        groups,  # type: ignore[arg-type]
        archive,
        album="No Quarter",
        artist="Page & Plant",
        acts=("Page & Plant", "Page & Plant"),
        year=1994,
    )

    assert groups.searches == [("No Quarter", "Page & Plant", 5), ("No Quarter", None, 25)]
    assert editions.release_group_ids == (_NO_QUARTER_GROUP,)
    assert editions.original_release_ids == (_NO_QUARTER_1994,)
    assert archive.calls == []  # MusicBrainz says the edition has no archive front
    assert editions.images == ()


def test_find_editions_reports_an_unavailable_search() -> None:
    class Failing(_AlbumGroups):
        def search_album_release_groups(self, **_kwargs: Any) -> Any:
            raise RuntimeError("MusicBrainz is in the shared outage cooldown.")

    editions = find_reviewer_album_editions(
        Failing({}, {}),  # type: ignore[arg-type]
        _Archive({}),
        album="No Quarter",
        artist="Page & Plant",
        acts=("Page & Plant",),
        year=1994,
    )

    assert editions.failed is True
    assert editions.release_group_ids == ()
    assert "unavailable" in editions.summary


# ---- discovery ------------------------------------------------------------------------------


def test_the_kings_get_the_1980_lp_cover_not_the_and_more_cd() -> None:
    store_kings = (_catalog("deezer", 365365, "The Kings", "The Kings Are Here"),)
    setup = _setup(
        hits={("The Kings Are Here", "The Kings"): (_KINGS_HIT,)},
        releases={_KINGS_GROUP: _KINGS_RELEASES},
        archive={_KINGS_1980: (_KINGS_LP_FRONT,), _KINGS_2000_CD: (_KINGS_CD_FRONT,)},
        apple=(_catalog("itunes", 65620768, "The Kings", "The Kings Are Here"),),
        deezer=store_kings,
    )

    discovery = _reviewer(
        setup, "The Kings", "The Kings Are Here", "1980", album_artist="The Kings"
    )

    recommended = recommended_artwork_candidate(discovery.candidates)
    assert recommended is not None and recommended.image == _KINGS_LP_FRONT
    assert setup.archive.calls == [_KINGS_1980]
    # The album is the reviewer's: catalogs search it, never the song title.
    assert setup.apple.album_searches == [("The Kings", "The Kings Are Here")]
    assert setup.apple.searches == [] and setup.deezer.searches == []
    # An Album group's clean original front needs no representative or master.
    assert setup.group_cover.calls == [] and setup.masters.calls == []
    outcome = next(
        item for item in discovery.source_outcomes if item.source == "MusicBrainz reviewer album"
    )
    assert outcome.state == "succeeded"


def test_two_stores_agreeing_on_reissue_art_rank_after_the_original_edition() -> None:
    """Apple and Deezer both carry the "and More" CD artwork as "The Kings Are Here"."""

    original = ArtworkCandidate(_KINGS_LP_FRONT, None)
    apple = ArtworkCandidate(_catalog("itunes", 65620768, "The Kings", "The Kings Are Here"), None)
    deezer = ArtworkCandidate(_catalog("deezer", 365365, "The Kings", "The Kings Are Here"), None)
    candidates = [apple, deezer, original]
    hashes = {0: "ffff0000ffff0000", 1: "ffff0000ffff0001", 2: "0000ffff0000ffff"}
    agreement = {0: 0, 1: 0}
    context = ArtworkRankingContext(album="The Kings Are Here", original_release_ids=(_KINGS_1980,))

    ranked = rank_with_cross_provider_consensus(
        candidates, context, agreement=agreement, design_hashes=hashes
    )
    assert ranked[0] is original
    # Without the reviewer's original editions the agreeing stores win, as before.
    plain = rank_with_cross_provider_consensus(
        candidates,
        ArtworkRankingContext(album="The Kings Are Here"),
        agreement=agreement,
        design_hashes=hashes,
    )
    assert plain[0] is apple
    # A store copy of the original design is not penalized.
    same_design = {0: "0000ffff0000ffff", 1: "ffff0000ffff0001", 2: "0000ffff0000fffe"}
    ranked_same = rank_with_cross_provider_consensus(
        candidates, context, agreement={0: 2, 2: 2}, design_hashes=same_design
    )
    assert ranked_same[0] is apple and ranked_same[1] is original


def test_the_soundtrack_is_searched_by_its_album_artist() -> None:
    """Lulu's title song: the reviewer named John Barry's 1974 soundtrack. Its 1974 editions
    have no archive front, so the group's representative front and the Discogs master are
    offered."""

    representative = CoverArtImage(
        image_id=34644857127,
        image_url="https://coverartarchive.org/release/83cd6b4a-7cff-4d39-a36a-48260b72295f/1.jpg",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
        provider_url=f"https://coverartarchive.org/release-group/{_GOLDEN_GUN_GROUP}",
    )
    back = CoverArtImage(
        image_id=34644857631,
        image_url="https://coverartarchive.org/release/83cd6b4a-7cff-4d39-a36a-48260b72295f/2.jpg",
        thumbnail_urls=(),
        types=("Back",),
        front=False,
        back=True,
        approved=True,
        comment=None,
        provider_url=f"https://coverartarchive.org/release-group/{_GOLDEN_GUN_GROUP}",
    )
    master = _master(
        87545, "John Barry", "The Man With The Golden Gun (Original Motion Picture Soundtrack)"
    )
    setup = _setup(
        hits={
            ("The Man With the Golden Gun", "John Barry"): (
                _hit(
                    _GOLDEN_GUN_GROUP,
                    "The Man With the Golden Gun",
                    "John Barry",
                    "1974",
                    "Album",
                    "Soundtrack",
                ),
            )
        },
        releases={
            _GOLDEN_GUN_GROUP: (
                _release(_GOLDEN_GUN_1974, "The Man With the Golden Gun", "1974", front=False),
            )
        },
        group_covers={_GOLDEN_GUN_GROUP: (representative, back)},
        masters=(master,),
    )

    discovery = _reviewer(
        setup,
        "Lulu",
        "The Man With the Golden Gun",
        "1974",
        album_artist="John Barry",
        title="The Man With The Golden Gun",
    )

    assert setup.groups.searches[0] == ("The Man With the Golden Gun", "John Barry", 5)
    assert setup.apple.album_searches == [("John Barry", "The Man With the Golden Gun")]
    assert setup.group_cover.calls == [_GOLDEN_GUN_GROUP]
    assert setup.masters.calls == [("John Barry", "The Man With the Golden Gun", 1974)]
    offered = [candidate.image for candidate in discovery.candidates]
    assert representative in offered and master in offered and back not in offered
    recommended = recommended_artwork_candidate(discovery.candidates)
    assert recommended is not None and recommended.image == representative


def test_another_acts_album_of_the_title_is_not_offered_for_a_reviewer_album() -> None:
    simeone = _master(203994, "The Harry Simeone Chorale", "Sing We Now Of Christmas")
    setup = _setup(
        apple=(_catalog("itunes", 482376282, "Taylor Festival Choir", "Sing We Now of Christmas"),),
        deezer=(_catalog("deezer", 110608642, "Louis Landon", "Sing We Now of Christmas"),),
        masters=(simeone, _master(1, "Down East Boys", "Sing We Now of Christmas")),
    )

    discovery = _reviewer(
        setup,
        "Harry Simeone Chorale",
        "Sing We Now of Christmas",
        "1958",
        album_artist="Harry Simeone Chorale",
    )

    assert [candidate.image for candidate in discovery.candidates] == [simeone]
    recommended = recommended_artwork_candidate(discovery.candidates)
    assert recommended is not None and recommended.image == simeone
    # No album group matched, so no representative cover was asked for.
    assert setup.group_cover.calls == []


def test_an_album_master_replaces_the_covers_of_a_single_of_the_title() -> None:
    """The Hollies: MusicBrainz has the 1969 UK single (its front is the label); Discogs has the
    1969 US album."""

    label = _archive(_HOLLIES_SINGLE_1969, 44624009355, "Front", "Medium")
    album_master = _master(407705, "The Hollies", "He Ain't Heavy, He's My Brother")
    album = f"He Ain{_APOSTROPHE}t Heavy, He{_APOSTROPHE}s My Brother"
    setup = _setup(
        hits={
            (album, "The Hollies"): (
                _hit(
                    _HOLLIES_SINGLE_GROUP,
                    "He Ain't Heavy, He's My Brother",
                    "The Hollies",
                    "1969-09-19",
                    "Single",
                ),
            )
        },
        releases={
            _HOLLIES_SINGLE_GROUP: (
                _release(_HOLLIES_SINGLE_1969, "He Ain't Heavy, He's My Brother", "1969-09-19"),
            )
        },
        archive={_HOLLIES_SINGLE_1969: (label,)},
        masters=(album_master,),
    )

    discovery = _reviewer(setup, "The Hollies", album, "1969", album_artist="The Hollies")

    assert [candidate.image for candidate in discovery.candidates] == [album_master]
    outcome = next(
        item for item in discovery.source_outcomes if item.source == "MusicBrainz reviewer album"
    )
    assert outcome.state == "no_match" and "single" in outcome.summary


def test_a_single_of_the_title_stays_without_an_album_master() -> None:
    sleeve = _archive(_HOLLIES_SINGLE_1969, 1)
    setup = _setup(
        hits={("Song", "Act"): (_hit(_HOLLIES_SINGLE_GROUP, "Song", "Act", "1969", "Single"),)},
        releases={_HOLLIES_SINGLE_GROUP: (_release(_HOLLIES_SINGLE_1969, "Song", "1969"),)},
        archive={_HOLLIES_SINGLE_1969: (sleeve,)},
    )

    discovery = _reviewer(setup, "Act", "Song", "1969")

    recommended = recommended_artwork_candidate(discovery.candidates)
    assert recommended is not None and recommended.image == sleeve
    assert setup.masters.calls == [("Act", "Song", 1969)]
    # A single's representative is its own cover, which its editions already offered.
    assert setup.group_cover.calls == []


def test_an_attached_release_keeps_the_existing_discovery() -> None:
    setup = _setup(
        archive={_KINGS_1980: (_KINGS_LP_FRONT,)},
        apple=(_catalog("itunes", 65620768, "The Kings", "The Kings Are Here"),),
    )

    discovery = setup.service.discover(
        _KINGS_1980,
        artist="The Kings",
        album="The Kings Are Here",
        title="Switchin' to Glide",
        context_id="manual-values-with-release",
        release_group_id=_KINGS_GROUP,
        reviewer_album=True,
        load_previews=False,
    )

    # 0.7.90 (ruling an): the only browse is the editions' countries (the original country's
    # front first); no reviewer-album search.
    assert setup.groups.searches == [] and setup.groups.browsed == [_KINGS_GROUP]
    assert setup.apple.album_searches == []
    assert setup.apple.searches == [("The Kings", "The Kings Are Here", "Switchin' to Glide")]
    assert discovery.candidates[0].image == _KINGS_LP_FRONT


def test_a_researched_candidate_keeps_the_existing_discovery() -> None:
    setup = _setup(apple=(_catalog("itunes", 7, "The Kings", "The Kings Are Here"),))

    setup.service.discover(
        None,
        artist="The Kings",
        album="The Kings Are Here",
        title="Switchin' to Glide",
        context_id="catalog-only-candidate",
        load_previews=False,
    )

    assert setup.groups.searches == []
    assert setup.groups.legacy_searches == [("The Kings", "The Kings Are Here")]
    assert setup.apple.searches == [("The Kings", "The Kings Are Here", "Switchin' to Glide")]
    assert setup.masters.calls == []


def test_a_gateway_without_the_album_search_keeps_the_0724_album_match() -> None:
    class Legacy:
        provider_name = "MusicBrainz release-group editions"

        def __init__(self) -> None:
            self.searches: list[tuple[str, str]] = []

        def search_release_group_ids(self, *, artist: str, album: str, limit: int) -> Any:
            self.searches.append((artist, album))
            return ()

        def release_ids(self, release_group_id: str, *, limit: int) -> Any:
            return ()

    legacy = Legacy()
    service = ArtworkDiscoveryService(
        _Archive({}),
        None,
        catalog_gateways=(_Catalog("Apple iTunes", ()),),  # type: ignore[arg-type]
        release_group_gateway=legacy,  # type: ignore[arg-type]
    )

    service.discover(
        None,
        artist="Lulu",
        album="The Man With the Golden Gun",
        title="The Man With The Golden Gun",
        context_id="manual-values-candidate",
        album_artist="John Barry",
        reviewer_album=True,
        load_previews=False,
    )

    assert legacy.searches == [("John Barry", "The Man With the Golden Gun")]


# ---- automation surfaces --------------------------------------------------------------------


def test_artwork_discover_marks_a_manual_values_candidate_as_the_reviewers_album(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0730-reviewer-album")
    service = AutomationService.open(seeded.app_paths)
    calls: list[dict[str, Any]] = []

    class Discovery:
        def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
            calls.append({"release_id": release_id, **kwargs})
            return ArtworkDiscovery(release=None, candidates=(), context_id=kwargs["context_id"])

    monkeypatch.setattr(
        "beatneat.automation.service.create_artwork_discovery_service",
        lambda *_args, **_kwargs: Discovery(),
    )
    try:
        researched = service.invoke(
            "review.candidates.list", {"path": str(seeded.source_path), "limit": 5}
        )["items"][0]
        service.invoke(
            "artwork.discover",
            {"path": str(seeded.source_path), "candidate_id": researched["id"]},
        )
        values = service.approve_values(
            seeded.source_path,
            album="The Kings Are Here",
            album_artist="The Kings",
            date="1980",
            evidence_note="The Kings Are Here (1980); research proposed a 2013 radio single.",
        )
        service.invoke(
            "artwork.discover",
            {"path": str(seeded.source_path), "candidate_id": values["candidate_id"]},
        )
    finally:
        service.close()

    assert [call["reviewer_album"] for call in calls] == [False, True]
    reviewer = calls[1]
    assert reviewer["release_id"] is None and reviewer["release_group_id"] is None
    assert (reviewer["album"], reviewer["album_artist"], reviewer["original_release_date"]) == (
        "The Kings Are Here",
        "The Kings",
        "1980",
    )
