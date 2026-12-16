"""v0.7.24: a cover for reviewer-supplied values must be the right act's album.

Example: review.approve_values recorded two manual-values
candidates without a researched release (no MusicBrainz release context), so artwork discovery
searched the catalogs by artist and album title. Apple's album-title fallback answered with
another act's album of the same title, and Full Auto embedded it:

* Gabrielle "Dreams", album "Find Your Way" (1993): the vocal group Acappella's "Find Your Way"
  (Apple collection 314135322);
* Nick Gilder "Hot Child In The City", album "City Nights" (1978): another act's "City Nights"
  (Apple collection 1802289202).

The candidate the files were identified as afterwards (with MusicBrainz context) offered the right
covers first: the Cover Art Archive for Gabrielle, Discogs for Nick Gilder. Catalog answers here
are synthetic but shaped like those responses; no provider is contacted.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
    artwork_album_artist,
    artwork_names_another_act,
    recommended_artwork_candidate,
)
from beatneat.application.proposal_quality import credits_name_same_act
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease

_NOW = datetime(2026, 9, 30, tzinfo=UTC)
_GABRIELLE_GROUP = "074d197e-0e9a-3952-bec2-5f99844a272b"
_GABRIELLE_RELEASE = "f8554cdf-c6c3-4d0c-ae5b-4403b51b347e"
_CITY_NIGHTS_GROUP = "5b6c7d8e-1111-4222-8333-944455556666"
_CITY_NIGHTS_RELEASE = "6c7d8e9f-2222-4333-8444-a55566667777"


def _apple(collection_id: int, artist: str, album: str) -> CoverArtImage:
    return CoverArtImage(
        image_id=collection_id,
        image_url=f"https://is1-ssl.mzstatic.com/image/thumb/Music/{collection_id}/3000x3000bb.jpg",
        thumbnail_urls=(
            (
                "100",
                f"https://is1-ssl.mzstatic.com/image/thumb/Music/{collection_id}/100x100bb.jpg",
            ),
        ),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=f"{artist} · {album}",
        provider_key="itunes",
        provider_name="Apple iTunes",
        provider_url=f"https://music.apple.com/us/album/{collection_id}",
    )


def _archive(release_id: str, image_id: int) -> CoverArtImage:
    return CoverArtImage(
        image_id=image_id,
        image_url=f"https://coverartarchive.org/release/{release_id}/{image_id}.jpg",
        thumbnail_urls=(("1200", f"https://coverartarchive.org/release/{release_id}/1200.jpg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )


def _discogs(release_number: int, artist: str, album: str) -> CoverArtImage:
    return CoverArtImage(
        image_id=release_number * 100,
        image_url=f"https://i.discogs.com/{release_number}/cover.jpeg",
        thumbnail_urls=(("600", f"https://i.discogs.com/{release_number}/cover-600.jpeg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=f"{artist} · {album}",
        provider_key="discogs",
        provider_name="Discogs",
        provider_url=f"https://www.discogs.com/release/{release_number}",
    )


_ACAPPELLA = _apple(314135322, "Acappella", "Find Your Way")
_OTHER_CITY_NIGHTS = _apple(1802289202, "Another Act", "City Nights")
_GABRIELLE_ARCHIVE = _archive(_GABRIELLE_RELEASE, 31954845007)
_NICK_GILDER_DISCOGS = _discogs(1469507, "Nick Gilder", "City Nights")


class _Archive:
    """Cover Art Archive: only the MusicBrainz releases the album match resolves."""

    def __init__(self, images: dict[str, tuple[CoverArtImage, ...]]) -> None:
        self._images = images
        self.calls: list[str] = []

    def release(self, release_id: str) -> CoverArtRelease:
        self.calls.append(release_id)
        return CoverArtRelease(release_id, self._images.get(release_id, ()), _NOW, False)


class _Catalog:
    def __init__(self, name: str, images: tuple[CoverArtImage, ...]) -> None:
        self.provider_name = name
        self._images = images
        self.searches: list[tuple[str, str | None, str | None]] = []

    def search(self, *, artist: str, album: str | None, title: str | None) -> Any:
        self.searches.append((artist, album, title))
        return self._images


class _AlbumMatch:
    """The existing MusicBrainz artist+album bridge (exact on both cues)."""

    provider_name = "MusicBrainz release-group editions"

    def __init__(self, groups: dict[tuple[str, str], str], releases: dict[str, str]) -> None:
        self._groups = groups
        self._releases = releases
        self.searches: list[tuple[str, str]] = []

    def search_release_group_ids(self, *, artist: str, album: str, limit: int) -> tuple[str, ...]:
        self.searches.append((artist, album))
        group = self._groups.get((artist, album))
        return () if group is None else (group,)

    def release_ids(self, release_group_id: str, *, limit: int) -> tuple[str, ...]:
        release = self._releases.get(release_group_id)
        return () if release is None else (release,)


class _LinkedDiscogs:
    provider_name = "Discogs"

    def __init__(self, images: dict[str, tuple[CoverArtImage, ...]]) -> None:
        self._images = images

    def release_artwork(self, release_id: str) -> tuple[CoverArtImage, ...]:
        return self._images.get(release_id, ())


def _service(
    apple: tuple[CoverArtImage, ...],
    *,
    archive: dict[str, tuple[CoverArtImage, ...]] | None = None,
    discogs: dict[str, tuple[CoverArtImage, ...]] | None = None,
    album_match: _AlbumMatch | None = None,
    aliases_match: Any = None,
) -> tuple[ArtworkDiscoveryService, _Archive, _AlbumMatch]:
    gateway = _Archive(archive or {})
    match = album_match or _AlbumMatch(
        {
            ("Gabrielle", "Find Your Way"): _GABRIELLE_GROUP,
            ("Nick Gilder", "City Nights"): _CITY_NIGHTS_GROUP,
        },
        {_GABRIELLE_GROUP: _GABRIELLE_RELEASE, _CITY_NIGHTS_GROUP: _CITY_NIGHTS_RELEASE},
    )
    service = ArtworkDiscoveryService(
        gateway,
        None,
        catalog_gateways=(_Catalog("Apple iTunes", apple), _Catalog("Deezer album", ())),
        linked_release_gateways=(_LinkedDiscogs(discogs or {}),),
        release_group_gateway=match,  # type: ignore[arg-type]
        artist_aliases_match=aliases_match,
    )
    return service, gateway, match


def _values_discovery(service: ArtworkDiscoveryService, artist: str, album: str) -> Any:
    """Discovery for a manual-values candidate: no MusicBrainz release or album group."""

    return service.discover(
        None,
        artist=artist,
        album=album,
        title="Dreams",
        context_id="manual-values-candidate",
        load_previews=False,
    )


# ---- the reviewed cases ---------------------------------------------------------------------


def test_gabrielle_gets_her_own_find_your_way_not_acappellas() -> None:
    service, archive, match = _service(
        (_ACAPPELLA,), archive={_GABRIELLE_RELEASE: (_GABRIELLE_ARCHIVE,)}
    )

    discovery = _values_discovery(service, "Gabrielle", "Find Your Way")

    # Acappella's cover did not count as a found cover, so the album match looked for
    # Gabrielle's own MusicBrainz album of that title.
    assert match.searches == [("Gabrielle", "Find Your Way")]
    assert archive.calls == [_GABRIELLE_RELEASE]
    offered = {candidate.image.image_id: candidate for candidate in discovery.candidates}
    assert offered[_ACAPPELLA.image_id].another_act is True
    assert offered[_GABRIELLE_ARCHIVE.image_id].another_act is False
    recommended = recommended_artwork_candidate(discovery.candidates)
    assert recommended is not None and recommended.image.image_id == _GABRIELLE_ARCHIVE.image_id
    assert discovery.candidates[-1].image == _ACAPPELLA


def test_nick_gilder_gets_the_linked_discogs_city_nights() -> None:
    service, _archive_gateway, _match = _service(
        (_OTHER_CITY_NIGHTS,), discogs={_CITY_NIGHTS_RELEASE: (_NICK_GILDER_DISCOGS,)}
    )

    discovery = _values_discovery(service, "Nick Gilder", "City Nights")

    recommended = recommended_artwork_candidate(discovery.candidates)
    assert recommended is not None and recommended.image == _NICK_GILDER_DISCOGS
    assert [candidate.another_act for candidate in discovery.candidates] == [False, True]


def test_without_the_acts_own_cover_nothing_is_recommended() -> None:
    """No provider offers the act's album: the file keeps its current cover, as before."""

    service, _archive_gateway, _match = _service((_ACAPPELLA,), album_match=_AlbumMatch({}, {}))

    discovery = _values_discovery(service, "Gabrielle", "Find Your Way")

    assert [candidate.image for candidate in discovery.candidates] == [_ACAPPELLA]
    assert discovery.candidates[0].another_act is True
    assert recommended_artwork_candidate(discovery.candidates) is None


# ---- the same act ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("album_artist", "artist"),
    [
        ("Gabrielle", "Gabrielle"),
        ("GABRIELLE", "Gabrielle"),
        ("Santana", "Santana feat. Rob Thomas"),
        ("Gabrielle feat. East 17", "Gabrielle"),
        ("Louis Armstrong and His Orchestra", "Louis Armstrong"),
        ("Duke Ellington & His Famous Orchestra", "Duke Ellington"),
        ("The Notorious B.I.G.", "Notorious B.I.G."),
        ("P!nk", "Pink"),
        ("Peabo Bryson & Regina Belle", "Peabo Bryson"),
    ],
)
def test_a_featured_or_orchestra_credit_is_the_same_act(album_artist: str, artist: str) -> None:
    image = _apple(1, album_artist, "Album")

    assert credits_name_same_act(album_artist, artist)
    assert not artwork_names_another_act(image, artist)


@pytest.mark.parametrize(
    ("album_artist", "artist"),
    [
        ("Acappella", "Gabrielle"),
        ("Another Act", "Nick Gilder"),
        ("Various Artists", "Gabrielle"),
        ("Rob Thomas", "Santana"),
    ],
)
def test_another_act_is_named(album_artist: str, artist: str) -> None:
    assert artwork_names_another_act(_apple(1, album_artist, "Album"), artist)


def test_featured_credit_cover_is_recommended_without_release_context() -> None:
    orchestra = _apple(7, "Louis Armstrong and His Orchestra", "Satchmo Serenades")
    service, _archive_gateway, _match = _service((orchestra,))

    discovery = _values_discovery(service, "Louis Armstrong", "Satchmo Serenades")

    recommended = recommended_artwork_candidate(discovery.candidates)
    assert recommended is not None and recommended.image == orchestra
    assert recommended.another_act is False


def test_a_musicbrainz_alias_of_the_act_is_the_same_act() -> None:
    kanji = _apple(8, "宇多田ヒカル", "First Love")
    calls: list[tuple[str, str]] = []

    def aliases_match(album_artist: str, artist: str) -> bool:
        calls.append((album_artist, artist))
        return (album_artist, artist) == ("宇多田ヒカル", "Hikaru Utada")

    service, _archive_gateway, _match = _service((kanji,), aliases_match=aliases_match)

    discovery = _values_discovery(service, "Hikaru Utada", "First Love")

    assert discovery.candidates[0].another_act is False
    assert calls and set(calls) == {("宇多田ヒカル", "Hikaru Utada")}
    assert artwork_names_another_act(kanji, "Hikaru Utada")  # without the alias graph


def test_a_soundtrack_or_the_candidates_album_artist_is_not_another_act() -> None:
    """Example: Celine Dion's "When I Fall in Love" with the reviewer's album "Sleepless in
    Seattle: Original Motion Picture Soundtrack" got Apple's Various Artists soundtrack cover
    (collection 388154937), the right one. A soundtrack or compilation is credited to others by
    nature; the candidate's own album artist is its act too."""

    soundtrack = "Sleepless in Seattle: Original Motion Picture Soundtrack"
    various = _apple(388154937, "Various Artists", soundtrack)

    assert not artwork_names_another_act(various, "Céline Dion", album=soundtrack)
    assert not artwork_names_another_act(
        _apple(9, "Santana", "Supernatural"), "Rob Thomas", album_artist="Santana"
    )
    assert not artwork_names_another_act(
        _apple(9, "Another Act", "Album"), "Rob Thomas", album_artist="Various Artists"
    )
    # A Various Artists album of the act's own album title is another act's.
    assert artwork_names_another_act(
        _apple(10, "Various Artists", "Find Your Way"), "Gabrielle", album="Find Your Way"
    )


def test_the_candidates_album_artist_reaches_discovery() -> None:
    santana = _apple(11, "Santana", "Supernatural")
    service, _archive_gateway, _match = _service((santana,))

    discovery = service.discover(
        None,
        artist="Rob Thomas",
        album="Supernatural",
        title="Smooth",
        context_id="manual-values-candidate",
        album_artist="Santana",
        load_previews=False,
    )

    assert [candidate.another_act for candidate in discovery.candidates] == [False]


def test_only_catalogs_searched_by_album_title_can_name_another_act() -> None:
    """Discogs covers come from MusicBrainz-linked releases; archive, folder and Plex covers name
    no album artist."""

    assert artwork_album_artist(_NICK_GILDER_DISCOGS) == "Nick Gilder"
    assert not artwork_names_another_act(_discogs(1, "Nick Gilder (2)", "City Nights"), "Nick")
    assert not artwork_names_another_act(_GABRIELLE_ARCHIVE, "Gabrielle")
    assert artwork_album_artist(_GABRIELLE_ARCHIVE) is None
    assert not artwork_names_another_act(_ACAPPELLA, None)
    assert not artwork_names_another_act(_ACAPPELLA, "Various Artists")


# ---- the release-context path is unchanged --------------------------------------------------


def test_with_release_context_nothing_is_marked_and_the_ranking_is_unchanged() -> None:
    # 0.7.31: a store album of another act is no longer offered with release context at all
    # (test_v0731_artwork_act_and_original.py); the act's own covers keep their order.
    service, archive, match = _service(
        (_ACAPPELLA,), archive={_GABRIELLE_RELEASE: (_GABRIELLE_ARCHIVE,)}
    )

    discovery = service.discover(
        _GABRIELLE_RELEASE,
        artist="Gabrielle",
        album="Find Your Way",
        title="Dreams",
        context_id="researched-candidate",
        release_group_id=_GABRIELLE_GROUP,
        load_previews=False,
    )

    assert all(candidate.another_act is False for candidate in discovery.candidates)
    assert [candidate.image.image_id for candidate in discovery.candidates] == [
        _GABRIELLE_ARCHIVE.image_id,
    ]
    assert match.searches == []  # the album group is known; no album match is needed
    assert archive.calls[0] == _GABRIELLE_RELEASE
    recommended = recommended_artwork_candidate(discovery.candidates)
    assert recommended is not None and recommended.image.image_id == _GABRIELLE_ARCHIVE.image_id


def test_an_exact_catalog_collection_is_never_another_acts() -> None:
    class Collection:
        provider_name = "Apple iTunes"

        def lookup_collection(
            self, collection_id: int, *, artist: str, album: str, is_cancelled: Any = None
        ) -> tuple[CoverArtImage, ...]:
            return (_apple(collection_id, "Acappella", album),)

    service = ArtworkDiscoveryService(_Archive({}), None, itunes_collection_gateway=Collection())

    discovery = service.discover(
        "itunes-collection-314135322",
        artist="Gabrielle",
        album="Find Your Way",
        title="Dreams",
        context_id="independent-original-album",
        load_previews=False,
    )

    assert [candidate.another_act for candidate in discovery.candidates] == [False]


# ---- automation surfaces --------------------------------------------------------------------


def test_the_discovery_document_marks_and_skips_another_acts_album(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-another-act-artwork")
    service = AutomationService.open(seeded.app_paths)

    class Discovery:
        def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
            assert release_id is None and kwargs["release_group_id"] is None
            return ArtworkDiscovery(
                release=None,
                candidates=(ArtworkCandidate(_ACAPPELLA, None, another_act=True),),
                context_id=kwargs["context_id"],
            )

    monkeypatch.setattr(
        "beatneat.automation.service.create_artwork_discovery_service",
        lambda *_args, **_kwargs: Discovery(),
    )
    try:
        values = service.approve_values(
            seeded.source_path,
            album="Find Your Way",
            evidence_note="The single's parent album per the label discography.",
        )
        document = service.invoke(
            "artwork.discover",
            {"path": str(seeded.source_path), "candidate_id": values["candidate_id"]},
        )
    finally:
        service.close()

    assert document["candidates"][0]["another_act"] is True
    assert document["recommended_candidate"] is None
    assert "another act" in str(document["recommendation_basis"])
