"""0.7.94 part B: artwork discovery found no cover for three reviewer albums.

Follow-up e: ``artwork.discover`` with ``reviewer_values`` returned no
candidate for

* Full Blown Rose "Demos" (2004-04-29; ruling bz): no front exists on the Cover Art Archive,
  Deezer, Apple or Discogs - a provider data gap, not a filter (the representative cover covers
  it);
* "P. Diddy & Bad Boy Records Present... We Invented the Remix" (2002-05-14, album artist P.
  Diddy; ruling cc): MusicBrainz group 4d7f9341 (Album + Compilation, Remix) has fronts on the
  Cover Art Archive, Deezer album 458374145 is titled "We Invented The Remix";
* Baz Luhrmann "Something for Everybody" (1997; ruling cd): MusicBrainz group 6219c22b (Album +
  Compilation), and Discogs master 278046 is "Various - Bazmark Inq. Presents Something For
  Everybody (Music From The House Of Iona)" (1997, Australia).

All four discoveries in that 20-second window reported "MusicBrainz reviewer album: failed" (the
shared MusicBrainz limit, the A1 slow-down's business), so only the catalogs could answer, and
none did:

1. a presenter's prefix ("X Present... Title", "X Presents Title") was no title of the album, so
   Deezer's "We Invented The Remix" and Discogs' "Bazmark Inq. Presents Something For Everybody"
   did not match, and the catalogs were never asked for the presented title;
2. the reviewer album's another-act guard compared credits more narrowly than the researched
   candidate's (0.7.31): Deezer's "Diddy" was another act than "P. Diddy";
3. an album master Discogs credits to "Various" (an act-presented compilation) is never found by
   an artist-qualified master search, and a Various Artists album of the act's title is another
   act's (0.7.24) - the setting ``artwork_discogs_various_artists_master`` now offers one of the
   album's own year (``same_year``) or keeps the rule (``another_act``).

Provider answers are synthetic but shaped like the provider responses follow-up e cached; nothing
is contacted.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

import beatneat.application.provider_runtime as runtime
from beatneat.application.artwork_service import (
    ArtworkDiscoveryService,
    recommended_artwork_candidate,
    reviewer_album_original_editions,
)
from beatneat.application.provider_runtime import create_artwork_discovery_service
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import ProviderCacheRecord
from beatneat.domain.album_title import (
    album_titles_match,
    main_album_title,
    presented_album_title,
)
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease

# 0.8.36 (part RC): the act-and-album search is plain words (Deezer's artist filter finds
# nothing); the album-title search keeps its album filter.
from beatneat.providers.deezer import DeezerArtworkGateway, deezer_search_words
from beatneat.providers.discogs import DiscogsMasterArtworkGateway
from beatneat.providers.http import HttpRequest, ProviderHttpError
from beatneat.providers.musicbrainz import MusicBrainzAlbumSearchHit, MusicBrainzDatedRelease

_NOW = datetime(2026, 11, 1, tzinfo=UTC)
_ELLIPSIS = chr(0x2026)
_REMIX_ALBUM = f"P. Diddy & Bad Boy Records Present{_ELLIPSIS} We Invented the Remix"
_REMIX_GROUP = "4d7f9341-5629-31eb-97f1-a08803433c54"
_REMIX_US = "312ab60a-e1cd-41e2-8438-90150e3e971e"
_REMIX_XE = "305e50a3-61d5-4f33-b5cb-16a868b2d290"
_REMIX_JP = "5bc57418-130d-4a43-ad51-1050e73d23ca"
_DEMOS_GROUP = "6a66b041-bb23-4d3e-b66d-10030c90d843"
_DEMOS_RELEASE = "65d5a65d-b8a6-4f96-b956-7729f9a467fc"
_BAZ_GROUP = "6219c22b-d191-327a-8baf-190833c22fb2"
_BAZ_AU_1997 = "62cbd973-4fd5-4b40-87bc-5e0f1b1000af"
_BAZ_US_1998 = "4b4884fa-6ce9-4eae-b4b6-a112bf00e9f9"
_BAZ_MASTER_TITLE = (
    "Various - Bazmark Inq. Presents Something For Everybody (Music From The House Of Iona)"
)
_TOKEN = "fixture-token-not-a-secret"


# ---- fakes ------------------------------------------------------------------------------------


class _RoutingClient:
    """A provider HTTP client answering by the request's query (unknown queries: no result)."""

    def __init__(self, answers: dict[str, dict[str, object]], empty: dict[str, object]) -> None:
        self._answers = answers
        self._empty = empty
        self.requests: list[HttpRequest] = []
        self.requests_per_second = 1.0

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        query = parse_qs(urlsplit(request.url).query)
        key = (query.get("q") or [""])[0]
        if "artist" in query or "release_title" in query:
            key = f"artist={query['artist'][0]}&release_title={query['release_title'][0]}"
        return json.loads(json.dumps(self._answers.get(key, self._empty)))


class _Cache:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str], ProviderCacheRecord] = {}

    def get(self, *, provider: str, key: str, now: datetime | None = None) -> Any:
        return self.records.get((provider, key))

    def upsert(self, *, provider: str, key: str, payload: Any, **values: Any) -> Any:
        record = ProviderCacheRecord(
            provider=provider,
            key=key,
            payload=json.loads(json.dumps(payload)),
            retrieved_at=values.get("retrieved_at") or _NOW,
            expires_at=values.get("expires_at"),
        )
        self.records[(provider, key)] = record
        return record


class _Archive:
    def __init__(self, images: dict[str, tuple[CoverArtImage, ...]] | None = None) -> None:
        self._images = images or {}

    def release(self, release_id: str) -> CoverArtRelease:
        return CoverArtRelease(release_id, self._images.get(release_id, ()), _NOW, False)


class _MusicBrainz:
    """The MusicBrainz album search, unavailable (as observed) or answering as cached."""

    provider_name = "MusicBrainz release-group editions"

    def __init__(
        self,
        hits: dict[tuple[str, str | None], tuple[MusicBrainzAlbumSearchHit, ...]] | None = None,
        releases: dict[str, tuple[MusicBrainzDatedRelease, ...]] | None = None,
    ) -> None:
        self._hits = hits
        self._releases = releases or {}
        self.searches: list[tuple[str, str | None]] = []

    def search_album_release_groups(
        self, *, album: str, artist: str | None = None, limit: int = 5
    ) -> tuple[MusicBrainzAlbumSearchHit, ...]:
        self.searches.append((album, artist))
        if self._hits is None:
            raise ProviderHttpError("MusicBrainz is unavailable.", status=503, retryable=True)
        return self._hits.get((album, artist), ())

    def release_group_dated_releases(self, release_group_id: str) -> Any:
        return self._releases.get(release_group_id, ())

    def search_release_group_ids(self, *, artist: str, album: str, limit: int) -> Any:
        return ()

    def release_ids(self, release_group_id: str, *, limit: int) -> Any:
        return ()


class _NoAlbums:
    """A catalog (Apple) without the album."""

    def __init__(self, name: str) -> None:
        self.provider_name = name
        self.album_searches: list[tuple[str, str]] = []

    def search(self, *, artist: str, album: str | None, title: str | None) -> Any:
        return ()

    def search_album(self, *, artist: str, album: str) -> Any:
        self.album_searches.append((artist, album))
        return ()


def _deezer_row(album_id: int, artist: str, title: str) -> dict[str, object]:
    return {
        "id": album_id,
        "title": title,
        "artist": {"name": artist},
        "explicit_lyrics": False,
        "cover_xl": (
            f"https://cdn-images.dzcdn.net/images/cover/{album_id:032x}/1000x1000-000000-80-0-0.jpg"
        ),
    }


def _master_row(master_id: int, combined: str, year: object, *formats: str) -> dict[str, object]:
    return {
        "id": master_id,
        "master_id": master_id,
        "type": "master",
        "title": combined,
        "year": year,
        "format": list(formats or ("CD", "Compilation")),
        "cover_image": f"https://i.discogs.com/{master_id}/cover.jpeg",
        "thumb": f"https://i.discogs.com/{master_id}/thumb.jpeg",
    }


def _deezer(answers: dict[str, dict[str, object]]) -> tuple[DeezerArtworkGateway, _RoutingClient]:
    client = _RoutingClient(answers, {"data": []})
    gateway = DeezerArtworkGateway(http_client=client, cache=_Cache(), now=lambda: _NOW)  # type: ignore[arg-type]
    return gateway, client


def _discogs(
    answers: dict[str, dict[str, object]],
) -> tuple[DiscogsMasterArtworkGateway, _RoutingClient]:
    client = _RoutingClient(answers, {"results": []})
    gateway = DiscogsMasterArtworkGateway(
        http_client=client,  # type: ignore[arg-type]
        cache=_Cache(),  # type: ignore[arg-type]
        now=lambda: _NOW,
        token=_TOKEN,
    )
    return gateway, client


def _service(
    *,
    deezer: Any = None,
    masters: Any = None,
    musicbrainz: _MusicBrainz | None = None,
    archive: dict[str, tuple[CoverArtImage, ...]] | None = None,
    **options: Any,
) -> ArtworkDiscoveryService:
    return ArtworkDiscoveryService(
        _Archive(archive),
        None,
        catalog_gateways=(_NoAlbums("Apple iTunes"), deezer or _NoAlbums("Deezer album")),  # type: ignore[arg-type]
        release_group_gateway=musicbrainz or _MusicBrainz(),  # type: ignore[arg-type]
        album_master_gateways=() if masters is None else (masters,),
        **options,
    )


def _reviewer(service: ArtworkDiscoveryService, artist: str, album: str, date: str) -> Any:
    return service.discover(
        None,
        artist=artist,
        album=album,
        title="Song",
        context_id="reviewer-values:fixture",
        release_date=date,
        original_release_date=date,
        album_artist=artist,
        reviewer_album=True,
        load_previews=False,
    )


def _queries(client: _RoutingClient) -> list[str]:
    return [
        (parse_qs(urlsplit(request.url).query).get("q") or ["<artist search>"])[0]
        for request in client.requests
    ]


# ---- 1. a presenter's prefix names the album ------------------------------------------------


@pytest.mark.parametrize(
    ("provider_title", "album"),
    [
        ("We Invented The Remix", _REMIX_ALBUM),
        ("We Invented the Remix", "P. Diddy & Bad Boy Records Present... We Invented the Remix"),
        (_BAZ_MASTER_TITLE.split(" - ", 1)[1], "Something for Everybody"),
        ("Eminem Presents: The Re-Up", "The Re-Up"),
        ("DJ Clue Presents - The Professional", "The Professional"),
    ],
)
def test_a_presenters_prefix_is_no_part_of_the_albums_title(
    provider_title: str, album: str
) -> None:
    assert album_titles_match(provider_title, album)
    assert album_titles_match(album, provider_title)


@pytest.mark.parametrize(
    ("title", "presented"),
    [
        (_REMIX_ALBUM, "We Invented the Remix"),
        (
            "Bazmark Inq. Presents Something For Everybody (Music From The House Of Iona)",
            "Something For Everybody (Music From The House Of Iona)",
        ),
        ("Eminem Presents: The Re-Up", "The Re-Up"),
        ("Christmas Presents", None),
        ("Presents of Mind", None),
        ("Santa's Presents for You", None),
        ("Christmas Presents From Elvis", None),
        ("Music Presented by Nobody", None),
        ("The Present Tense", None),
        ("Past Present Future", None),
        ("Christmas Presents Galore", None),
        ("DJ Clue Presents The Professional", "The Professional"),
        ("Jive Bunny Presents: Volume 2", None),
        ("Puff Daddy Presents: No Way Out", "No Way Out"),
        ("Christmas Presents: A Holiday Collection", "A Holiday Collection"),
        ("The Kings Are Here", None),
    ],
)
def test_the_presented_title(title: str, presented: str | None) -> None:
    assert presented_album_title(title) == presented


def test_the_main_title_still_names_the_album() -> None:
    # "Christmas Presents: A Holiday Collection" keeps its main title; the presented title is one
    # more key, never a replacement of the existing ones.
    assert main_album_title("Christmas Presents: A Holiday Collection") == "Christmas Presents"
    assert album_titles_match("Christmas Presents", "Christmas Presents: A Holiday Collection")
    assert main_album_title("No Quarter: Jimmy Page & Robert Plant Unledded") == "No Quarter"
    # Another album of the presented title's words is still another album.
    assert not album_titles_match("We Invented the Remix Vol. 2", _REMIX_ALBUM)
    assert not album_titles_match("Christmas", "Christmas Presents")


def test_an_edition_titled_with_its_presenter_is_an_original_edition() -> None:
    """The MusicBrainz group's earliest edition carried the presenter's title: it is still titled
    as the album, so the 1997 edition (not only the 1998 one) is an original edition."""

    releases = (
        MusicBrainzDatedRelease(
            _BAZ_AU_1997,
            "Bazmark Inq. Presents: Something for Everybody (Music From the House of Iona)",
            "1997",
            "AU",
            True,
        ),
        MusicBrainzDatedRelease(_BAZ_US_1998, "Something for Everybody", "1998-06-30", "US", True),
        MusicBrainzDatedRelease(
            "1c3e0a54-0000-4000-8000-000000002000", "Something for Everybody", "2000", "US", True
        ),
    )

    editions = reviewer_album_original_editions(
        releases, album="Something for Everybody", group_title="Something for Everybody"
    )

    assert [edition.release_id for edition in editions] == [_BAZ_AU_1997, _BAZ_US_1998]


def test_the_catalogs_are_asked_for_the_presented_title() -> None:
    """Deezer knows the album only as "We Invented The Remix"; the reviewer's full MusicBrainz
    title finds nothing, so the presented title is asked next (MusicBrainz unavailable)."""

    deezer, client = _deezer(
        {
            "P. Diddy We Invented the Remix": {
                "data": [_deezer_row(458374145, "P. Diddy", "We Invented The Remix")]
            }
        }
    )
    service = _service(deezer=deezer)

    discovery = _reviewer(service, "P. Diddy", _REMIX_ALBUM, "2002-05-14")

    assert [candidate.image.image_id for candidate in discovery.candidates] == [458374145]
    assert not discovery.candidates[0].another_act
    assert recommended_artwork_candidate(discovery.candidates) == discovery.candidates[0]
    assert _queries(client) == [
        deezer_search_words("P. Diddy", _REMIX_ALBUM),
        f'album:"{_REMIX_ALBUM}"',
        "P. Diddy We Invented the Remix",
    ]


def test_the_presented_title_is_asked_only_when_the_full_title_found_nothing() -> None:
    deezer, client = _deezer(
        {
            deezer_search_words("P. Diddy", _REMIX_ALBUM): {
                "data": [_deezer_row(1, "P. Diddy", _REMIX_ALBUM)]
            }
        }
    )

    discovery = _reviewer(_service(deezer=deezer), "P. Diddy", _REMIX_ALBUM, "2002-05-14")

    assert [candidate.image.image_id for candidate in discovery.candidates] == [1]
    assert len(client.requests) == 1


def test_a_title_without_a_presenter_asks_nothing_more() -> None:
    deezer, client = _deezer({})

    discovery = _reviewer(_service(deezer=deezer), "Full Blown Rose", "Demos", "2004-04-29")

    assert discovery.candidates == ()
    # The artist search only: a one-word title is never searched by title alone (0.7.30).
    assert _queries(client) == ["Full Blown Rose Demos"]


# ---- 2. the act under a shorter credit -------------------------------------------------------


def test_the_reviewer_albums_act_under_a_shorter_credit_is_not_another_act() -> None:
    """Deezer credits the album to "Diddy": the researched candidate's guard (0.7.31) keeps it,
    and so does the reviewer album's now (one credit's words inside the other's)."""

    row = _deezer_row(458374145, "Diddy", "We Invented The Remix")
    deezer, client = _deezer(
        {
            "P. Diddy We Invented the Remix": {"data": [row]},
            'album:"We Invented the Remix"': {"data": [row]},
        }
    )

    discovery = _reviewer(_service(deezer=deezer), "P. Diddy", "We Invented the Remix", "2002")

    assert [candidate.image.image_id for candidate in discovery.candidates] == [458374145]
    assert not discovery.candidates[0].another_act
    assert recommended_artwork_candidate(discovery.candidates) is not None
    # Deezer's own artist match refuses "Diddy"; the album-title search finds it.
    assert _queries(client) == [
        "P. Diddy We Invented the Remix",
        'album:"We Invented the Remix"',
    ]


def test_another_acts_album_of_the_title_is_still_not_offered() -> None:
    rows = [
        _deezer_row(5, "Acappella", "Find Your Way"),
        _deezer_row(6, "Various Artists", "Find Your Way"),
        _deezer_row(7, "坂本九", "Find Your Way"),
    ]
    deezer, _client = _deezer({'album:"Find Your Way"': {"data": rows}})

    discovery = _reviewer(_service(deezer=deezer), "Gabrielle", "Find Your Way", "1993")

    assert discovery.candidates == ()


# ---- 3. an album master Discogs credits to Various -------------------------------------------


def _baz_masters(year: object = "1997") -> tuple[DiscogsMasterArtworkGateway, _RoutingClient]:
    return _discogs(
        {
            "Baz Luhrmann Something for Everybody": {
                "results": [_master_row(278046, _BAZ_MASTER_TITLE, year)]
            }
        }
    )


def test_a_various_artists_master_of_the_albums_year_is_offered() -> None:
    masters, client = _baz_masters()

    discovery = _reviewer(
        _service(masters=masters), "Baz Luhrmann", "Something for Everybody", "1997"
    )

    assert [candidate.image.image_id for candidate in discovery.candidates] == [27804699]
    candidate = discovery.candidates[0]
    assert candidate.image.comment == (
        "Various · Bazmark Inq. Presents Something For Everybody (Music From The House Of Iona)"
    )
    assert not candidate.another_act
    assert recommended_artwork_candidate(discovery.candidates) == candidate
    # The artist-qualified master search (the act's own masters), then the free-text search.
    assert _queries(client) == ["<artist search>", "Baz Luhrmann Something for Everybody"]


def test_a_various_artists_master_of_another_year_stays_another_acts() -> None:
    masters, _client = _baz_masters("2003")

    discovery = _reviewer(
        _service(masters=masters), "Baz Luhrmann", "Something for Everybody", "1997"
    )

    assert discovery.candidates == ()


def test_another_act_keeps_the_rule_and_asks_nothing_more() -> None:
    masters, client = _baz_masters()

    discovery = _reviewer(
        _service(masters=masters, various_artists_masters=False),
        "Baz Luhrmann",
        "Something for Everybody",
        "1997",
    )

    assert discovery.candidates == ()
    assert _queries(client) == ["<artist search>"]


def test_a_various_artists_master_without_the_albums_year_is_not_offered() -> None:
    masters, _client = _baz_masters()

    discovery = _service(masters=masters).discover(
        None,
        artist="Baz Luhrmann",
        album="Something for Everybody",
        title="Song",
        context_id="reviewer-values:fixture",
        album_artist="Baz Luhrmann",
        reviewer_album=True,
        load_previews=False,
    )

    assert discovery.candidates == ()


def test_the_acts_own_master_needs_no_free_text_search() -> None:
    masters, client = _discogs(
        {
            "artist=Baz Luhrmann&release_title=Something for Everybody": {
                "results": [
                    _master_row(278047, "Baz Luhrmann - Something For Everybody", "1998"),
                ]
            }
        }
    )

    discovery = _reviewer(
        _service(masters=masters), "Baz Luhrmann", "Something for Everybody", "1997"
    )

    assert [candidate.image.image_id for candidate in discovery.candidates] == [27804799]
    assert len(client.requests) == 1


# ---- the replay -------------------------------------------------------------------------------


def test_follow_up_e_replay_with_musicbrainz_unavailable() -> None:
    """The three discoveries with MusicBrainz failing: the catalogs answer."""

    diddy = _deezer_row(458374145, "Diddy", "We Invented The Remix")
    deezer, _deezer_client = _deezer(
        {
            "P. Diddy We Invented the Remix": {"data": [diddy]},
            'album:"We Invented the Remix"': {"data": [diddy]},
        }
    )
    masters, _master_client = _baz_masters()
    service = _service(deezer=deezer, masters=masters, musicbrainz=_MusicBrainz(None))

    remix = _reviewer(service, "P. Diddy", _REMIX_ALBUM, "2002-05-14")
    baz = _reviewer(service, "Baz Luhrmann", "Something for Everybody", "1997")
    demos = _reviewer(service, "Full Blown Rose", "Demos", "2004-04-29")

    states = {outcome.source: outcome.state for outcome in remix.source_outcomes}
    assert states["MusicBrainz reviewer album"] == "failed"
    assert [candidate.image.provider_key for candidate in remix.candidates] == ["deezer"]
    assert [candidate.image.provider_key for candidate in baz.candidates] == ["discogs"]
    assert recommended_artwork_candidate(remix.candidates) is not None
    assert recommended_artwork_candidate(baz.candidates) is not None
    # Demos: no provider holds a front (a data gap; the representative cover answers it).
    assert demos.candidates == ()


def test_with_musicbrainz_answering_the_archive_fronts_come_first() -> None:
    """MusicBrainz's remix album (Album + Compilation, Remix) and demo album (Album +
    Soundtrack) are the reviewer's albums whatever their secondary types: no filter drops them."""

    def front(release_id: str, image_id: int) -> CoverArtImage:
        return CoverArtImage(
            image_id=image_id,
            image_url=f"https://coverartarchive.org/release/{release_id}/{image_id}.jpg",
            thumbnail_urls=(
                ("500", f"https://coverartarchive.org/release/{release_id}/{image_id}-500.jpg"),
            ),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=None,
        )

    hits = {
        (_REMIX_ALBUM, "P. Diddy"): (
            MusicBrainzAlbumSearchHit(
                _REMIX_GROUP,
                _REMIX_ALBUM,
                "P. Diddy",
                "2002-05-14",
                "Album",
                ("Compilation", "Remix"),
            ),
        ),
        ("Demos", "Full Blown Rose"): (
            MusicBrainzAlbumSearchHit(
                _DEMOS_GROUP, "Demos", "Full Blown Rose", "2004-04-29", "Album", ("Soundtrack",)
            ),
        ),
    }
    releases = {
        _REMIX_GROUP: (
            MusicBrainzDatedRelease(_REMIX_XE, _REMIX_ALBUM, "2002", "XE", True),
            MusicBrainzDatedRelease(_REMIX_US, _REMIX_ALBUM, "2002-05-14", "US", True),
            MusicBrainzDatedRelease(_REMIX_JP, "We Invented The Remix", "2002-06-05", "JP", False),
        ),
        _DEMOS_GROUP: (MusicBrainzDatedRelease(_DEMOS_RELEASE, "Demos", "2004-04-29", "US", True),),
    }
    archive = {
        _REMIX_XE: (front(_REMIX_XE, 31869771591),),
        _REMIX_US: (front(_REMIX_US, 7332997231),),
        _DEMOS_RELEASE: (front(_DEMOS_RELEASE, 1),),
    }
    service = _service(musicbrainz=_MusicBrainz(hits, releases), archive=archive)

    remix = _reviewer(service, "P. Diddy", _REMIX_ALBUM, "2002-05-14")
    demos = _reviewer(service, "Full Blown Rose", "Demos", "2004-04-29")

    assert {candidate.image.image_id for candidate in remix.candidates} == {
        31869771591,
        7332997231,
    }
    assert [candidate.image.image_id for candidate in demos.candidates] == [1]


# ---- the setting ------------------------------------------------------------------------------


def test_the_setting_reaches_the_discovery_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    monkeypatch.setattr(runtime, "_discogs_token", lambda _settings: _TOKEN)

    assert UserSettings().artwork_discogs_various_artists_master == "same_year"
    default = create_artwork_discovery_service(
        session_factory, UserSettings(online_lookup_enabled=True)
    )
    before = create_artwork_discovery_service(
        session_factory,
        UserSettings(
            online_lookup_enabled=True, artwork_discogs_various_artists_master="another_act"
        ),
    )

    assert default._various_artists_masters is True
    assert before._various_artists_masters is False
    with pytest.raises(ValueError):
        UserSettings(artwork_discogs_various_artists_master="always")  # type: ignore[arg-type]
