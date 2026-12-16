"""0.7.86: the providers of representative covers (Wikimedia Commons, generated text covers,
Deezer artists, Discogs artist images, MusicBrainz artists and Wikidata images) and the URL
policies of their images. Fake JSON clients and an in-memory cache; no network."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from io import BytesIO
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from beatneat.application.cover_renditions import larger_renditions
from beatneat.db.repositories import ProviderCacheRecord
from beatneat.domain.representative_cover import (
    cover_marker,
    marker_reason,
    representative_kind_of,
    searched_kinds,
)
from beatneat.providers.artwork_policy import (
    REVIEWER_URL_PROVIDERS,
    provider_artwork_url_permitted,
)
from beatneat.providers.generated_cover import (
    GeneratedCoverError,
    GeneratedCoverImageClient,
    GeneratedCoverSpec,
    generated_cover_url_permitted,
    render_generated_cover,
)
from beatneat.providers.http import HttpRequest, ProviderHttpError
from beatneat.providers.representative_sources import (
    DeezerArtistGateway,
    DiscogsArtistImageGateway,
    MusicBrainzArtistGateway,
    artist_key,
)
from beatneat.providers.reviewer_artwork import ReviewerArtworkError, ReviewerImageChoice
from beatneat.providers.wikidata import WikidataGateway
from beatneat.providers.wikimedia import (
    WikimediaCommonsGateway,
    license_allowed,
    license_class,
    parse_commons_images,
)

_NOW = datetime(2026, 10, 26, tzinfo=UTC)
_UPLOAD = "https://upload.wikimedia.org/wikipedia/commons"
# Since 2025 the API names renditions on thumb.wikimedia.org, with an analytics query.
_THUMBS = "https://thumb.wikimedia.org/wikipedia/commons"
_UTM = "utm_source=commons.wikimedia.org"
_PICTURE = "https://cdn-images.dzcdn.net/images/artist/" + "a" * 32 + "/1000x1000-000000-80-0-0.jpg"
_COVER = "https://cdn-images.dzcdn.net/images/cover/" + "b" * 32 + "/1000x1000-000000-80-0-0.jpg"


class _Client:
    def __init__(self, responses: list[object], *, rate: float = 1.0) -> None:
        self.responses = list(responses)
        self.requests: list[HttpRequest] = []
        self.requests_per_second = rate

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        answer = self.responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        assert isinstance(answer, dict)
        return answer


class _Cache:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str], ProviderCacheRecord] = {}

    def get(
        self, *, provider: str, key: str, now: datetime | None = None
    ) -> ProviderCacheRecord | None:
        del now
        return self.records.get((provider, key))

    def upsert(
        self,
        *,
        provider: str,
        key: str,
        payload: dict[str, object],
        retrieved_at: datetime | None = None,
        expires_at: datetime | None = None,
        **_unused: Any,
    ) -> ProviderCacheRecord:
        record = ProviderCacheRecord(
            provider=provider,
            key=key,
            payload=payload,
            retrieved_at=retrieved_at or _NOW,
            expires_at=expires_at,
        )
        self.records[(provider, key)] = record
        return record


def _page(
    title: str,
    *,
    license_name: str = "CC BY-SA 4.0",
    code: str = "cc-by-sa-4.0",
    width: int = 4000,
    height: int = 3000,
    mime: str = "image/jpeg",
    index: int = 1,
    artist: str = '<a href="//commons.wikimedia.org/wiki/User:Ann">Ann Example</a>',
    non_free: bool = False,
    description: str | None = None,
) -> dict[str, object]:
    name = title.replace(" ", "_")
    metadata: dict[str, object] = {
        "LicenseShortName": {"value": license_name},
        "License": {"value": code},
        "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0"},
        "Artist": {"value": artist},
        "AttributionRequired": {"value": "true"},
    }
    if non_free:
        metadata["NonFree"] = {"value": "true"}
    if description is not None:
        metadata["ImageDescription"] = {"value": description}
    return {
        "title": f"File:{title}",
        "index": index,
        "imageinfo": [
            {
                "url": f"{_UPLOAD}/a/ab/{name}?{_UTM}&utm_content=original",
                "descriptionurl": f"https://commons.wikimedia.org/wiki/File:{name}",
                "width": width,
                "height": height,
                "mime": mime,
                "thumburl": f"{_THUMBS}/thumb/a/ab/{name}/1280px-{name}?{_UTM}",
                "thumbwidth": 1280,
                "thumbheight": round(1280 * height / width),
                "extmetadata": metadata,
            }
        ],
    }


# ---- Wikimedia Commons ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "name", "non_free", "expected"),
    [
        ("pd", "Public domain", False, "public_domain"),
        ("pd-old-100", "Public domain", False, "public_domain"),
        ("cc0", "CC0", False, "cc0"),
        ("cc-by-4.0", "CC BY 4.0", False, "attribution"),
        ("cc-by-sa-3.0", "CC BY-SA 3.0", False, "share_alike"),
        ("gfdl", "GFDL", False, "share_alike"),
        ("cc-by-nc-2.0", "CC BY-NC 2.0", False, "non_free"),
        ("cc-by-nd-2.0", "CC BY-ND 2.0", False, "non_free"),
        ("cc-by-4.0", "CC BY 4.0", True, "non_free"),
        (None, None, False, "unknown"),
        ("custom", "Some licence", False, "unknown"),
    ],
)
def test_commons_licences_are_classified(
    code: str | None, name: str | None, non_free: bool, expected: str
) -> None:
    assert license_class(code, name, non_free=non_free) == expected


def test_the_licence_filter_keeps_only_the_chosen_classes() -> None:
    assert license_allowed("share_alike", "free")
    assert not license_allowed("share_alike", "free_no_share_alike")
    assert license_allowed("attribution", "free_no_share_alike")
    assert not license_allowed("attribution", "public_domain")
    assert license_allowed("cc0", "public_domain")
    for policy in ("free", "free_no_share_alike", "public_domain"):
        assert not license_allowed("unknown", policy)
        assert not license_allowed("non_free", policy)
    with pytest.raises(ValueError):
        license_allowed("cc0", "anything")


def test_commons_results_keep_usable_bitmaps_with_their_licence_and_author() -> None:
    payload = {
        "query": {
            "pages": [
                _page("Pipe organ.jpg", index=2),
                _page("Wedding rings.jpg", license_name="CC0", code="cc0", index=1),
                _page("Map of San Antonio.png", mime="image/png", index=3),
                _page("Tiny.jpg", width=150, height=150, index=4),
                _page("Panorama.jpg", width=6000, height=1000, index=5),
                _page("Drawing.svg", mime="image/svg+xml", index=6),
            ]
        }
    }

    images = parse_commons_images(payload)

    assert [image.title for image in images] == ["File:Wedding rings.jpg", "File:Pipe organ.jpg"]
    organ = images[1]
    assert organ.license_class == "share_alike" and organ.license_name == "CC BY-SA 4.0"
    assert organ.author == "Ann Example"  # the HTML is reduced to its text
    assert organ.attribution_required is True
    # The analytics query is dropped: the address names only the image.
    assert organ.image_url == f"{_THUMBS}/thumb/a/ab/Pipe_organ.jpg/1280px-Pipe_organ.jpg"
    assert organ.original_url == f"{_UPLOAD}/a/ab/Pipe_organ.jpg"
    assert (organ.width, organ.height) == (1280, 960)
    assert (
        organ.attribution() == '"Pipe organ.jpg" by Ann Example, CC BY-SA 4.0 (Wikimedia Commons)'
    )
    assert organ.image_id == images[1].image_id > 0
    assert parse_commons_images({}) == ()
    with pytest.raises(Exception, match="API error"):
        parse_commons_images({"error": {"code": "x"}})


def test_commons_searches_are_cached_and_name_the_tool() -> None:
    client = _Client([{"query": {"pages": [_page("Easter eggs.jpg")]}}])
    cache = _Cache()
    gateway = WikimediaCommonsGateway(http_client=client, cache=cache, now=lambda: _NOW)  # type: ignore[arg-type]

    first = gateway.search_images("Easter eggs", limit=4)
    second = gateway.search_images("easter  eggs", limit=4)

    assert len(client.requests) == 1  # the second search is the cached one (case, spaces folded)
    assert [image.title for image in first] == [image.title for image in second]
    url = client.requests[0].url
    assert url.startswith("https://commons.wikimedia.org/w/api.php?")
    assert "filetype%3Abitmap" in url and "gsrnamespace=6" in url
    assert "BeatNeat/" in client.requests[0].headers["User-Agent"]
    assert gateway.search_images("   ") == ()
    with pytest.raises(ValueError, match="one request per second"):
        WikimediaCommonsGateway(http_client=_Client([], rate=2.0), cache=cache, now=lambda: _NOW)  # type: ignore[arg-type]


def test_commons_poster_search_reads_plain_file_evidence_and_caches_separately() -> None:
    caption = "Concert poster for Example Band at Lantern Hall on 29 February 2004."
    title = "Poster scan.jpg"
    client = _Client(
        [
            {"query": {"pages": [_page(title)]}},
            {"query": {"pages": [_page(title, description=f"<p>{caption}</p>")]}},
        ]
    )
    gateway = WikimediaCommonsGateway(http_client=client, cache=_Cache(), now=lambda: _NOW)  # type: ignore[arg-type]
    words = '"Example Band" "Lantern Hall" 2004 poster'

    assert gateway.search_images(words, limit=12)[0].description is None
    poster = gateway.search_show_posters(words)
    assert poster[0].description == caption
    assert gateway.search_show_posters(words) == poster
    assert len(client.requests) == 2
    url = urlsplit(client.requests[-1].url)
    assert url.scheme == "https" and url.hostname == "commons.wikimedia.org"
    fields = parse_qs(url.query)
    assert fields["gsrsearch"] == [f"{words} filetype:bitmap"]
    assert fields["gsrnamespace"] == ["6"] and fields["gsrlimit"] == ["12"]
    assert "ImageDescription" in fields["iiextmetadatafilter"][0].split("|")


def test_commons_file_lookup_reads_named_files() -> None:
    client = _Client([{"query": {"pages": [_page("Justin Webb 2010.jpg", code="cc-by-3.0")]}}])
    gateway = WikimediaCommonsGateway(http_client=client, cache=_Cache(), now=lambda: _NOW)  # type: ignore[arg-type]

    images = gateway.file_images(["Justin Webb 2010.jpg", "bad|name.jpg"])

    assert [image.title for image in images] == ["File:Justin Webb 2010.jpg"]
    assert "titles=File%3AJustin+Webb+2010.jpg" in client.requests[0].url
    assert gateway.file_images([]) == ()


def test_wikidata_names_an_items_image_files() -> None:
    entity = {
        "entities": {
            "Q42": {
                "id": "Q42",
                "labels": {"en": {"value": "Example Band"}},
                "claims": {
                    "P18": [
                        {
                            "rank": "normal",
                            "mainsnak": {
                                "snaktype": "value",
                                "datavalue": {"value": "Example Band live.jpg"},
                            },
                        },
                        {
                            "rank": "deprecated",
                            "mainsnak": {
                                "snaktype": "value",
                                "datavalue": {"value": "Old.jpg"},
                            },
                        },
                    ]
                },
            }
        }
    }
    client = _Client([entity])
    gateway = WikidataGateway(http_client=client, cache=_Cache(), now=lambda: _NOW)  # type: ignore[arg-type]

    assert gateway.entity_image_files("Q42") == ("Example Band live.jpg",)
    assert gateway.entity_image_files("Q42") == ("Example Band live.jpg",)  # cached
    assert len(client.requests) == 1


# ---- generated text covers ------------------------------------------------------------------


def test_a_generated_cover_is_deterministic_and_addressed_by_its_text() -> None:
    spec = GeneratedCoverSpec.of(album="Whereever  I Go", artist="Justin Webb", date="2004-05")
    assert spec.document() == {"album": "Whereever I Go", "artist": "Justin Webb", "year": "2004"}
    url = spec.url()
    assert url.startswith("mp3gen:text-cover/v1/")
    assert GeneratedCoverSpec.from_url(url) == spec
    assert generated_cover_url_permitted(url)
    assert not generated_cover_url_permitted(url + "A")
    assert not generated_cover_url_permitted("mp3gen:text-cover/v1/!!!")
    assert (
        spec.image_id()
        == GeneratedCoverSpec.of(
            album="Whereever I Go", artist="Justin Webb", date="2004"
        ).image_id()
    )

    first = render_generated_cover(spec)
    assert render_generated_cover(spec) == first  # the same bytes every time
    with Image.open(BytesIO(first)) as image:
        assert image.size == (1000, 1000) and image.format == "PNG"
    other = render_generated_cover(GeneratedCoverSpec.of(album="Another", artist="Act"))
    assert hashlib.sha256(other).hexdigest() != hashlib.sha256(first).hexdigest()

    fetched = GeneratedCoverImageClient().fetch(url, maximum_bytes=5_000_000)
    assert fetched.data == first and fetched.final_url == url
    assert (fetched.width, fetched.height) == (1000, 1000)


def test_generated_cover_text_is_bounded() -> None:
    with pytest.raises(GeneratedCoverError):
        GeneratedCoverSpec(album="")
    with pytest.raises(GeneratedCoverError):
        GeneratedCoverSpec(album="x" * 201)
    with pytest.raises(GeneratedCoverError):
        GeneratedCoverSpec(album="A", year="94")
    long_title = GeneratedCoverSpec.of(album="word " * 60, artist="An Act")
    with Image.open(BytesIO(render_generated_cover(long_title))) as image:
        assert image.size == (1000, 1000)


# ---- URL policies and reviewer pins -----------------------------------------------------------


def test_the_representative_image_hosts_are_narrow() -> None:
    assert provider_artwork_url_permitted("wikimedia", f"{_UPLOAD}/a/ab/X.jpg")
    assert provider_artwork_url_permitted("wikimedia", f"{_UPLOAD}/thumb/a/ab/X.jpg/1280px-X.jpg")
    assert provider_artwork_url_permitted("wikimedia", f"{_THUMBS}/thumb/a/ab/X.jpg/1280px-X.jpg")
    assert not provider_artwork_url_permitted(
        "wikimedia", f"{_THUMBS}/thumb/a/ab/X.jpg/1280px-X.jpg?utm_source=x"
    )
    # A local Wikipedia upload may be non-free; another host never.
    assert not provider_artwork_url_permitted(
        "wikimedia", "https://upload.wikimedia.org/wikipedia/en/a/ab/X.jpg"
    )
    assert not provider_artwork_url_permitted(
        "wikimedia", "https://example.org/wikipedia/commons/X.jpg"
    )
    assert not provider_artwork_url_permitted(
        "wikimedia", "http://upload.wikimedia.org/wikipedia/commons/X.jpg"
    )
    assert provider_artwork_url_permitted("deezer", _PICTURE)
    assert provider_artwork_url_permitted("deezer", _COVER)
    assert not provider_artwork_url_permitted(
        "deezer", "https://cdn-images.dzcdn.net/images/misc/x.jpg"
    )
    spec_url = GeneratedCoverSpec.of(album="A", artist="B").url()
    assert provider_artwork_url_permitted("generated", spec_url)
    assert not provider_artwork_url_permitted("generated", "https://example.org/x.png")
    assert not provider_artwork_url_permitted("wikimedia", spec_url)
    assert {"wikimedia", "generated"} <= set(REVIEWER_URL_PROVIDERS)


def test_reviewer_pins_of_representative_images_carry_their_kind() -> None:
    commons = ReviewerImageChoice.for_url(f"{_UPLOAD}/a/ab/Organ.jpg", sha256="a" * 64)
    assert commons.provider_key == "wikimedia"
    assert commons.representative_kind == "unspecified"
    named = ReviewerImageChoice.for_url(
        f"{_UPLOAD}/a/ab/Organ.jpg", sha256="a" * 64, representative_kind="keyword_image"
    )
    image = named.cover_image()
    assert image.types[:2] == ("Representative", "keyword_image") and image.front is False
    assert named.document()["representative"] is True
    generated = ReviewerImageChoice.for_url(GeneratedCoverSpec.of(album="A", artist="B").url())
    assert generated.provider_key == "generated"
    assert generated.representative_kind == "generated_text_cover"
    picture = ReviewerImageChoice.for_url(_PICTURE)
    assert picture.representative_kind == "artist_photo"
    original = ReviewerImageChoice.for_url(_COVER)
    assert original.representative_kind is None and original.cover_image().front is True
    with pytest.raises(ReviewerArtworkError):
        ReviewerImageChoice.for_url(_COVER, representative_kind="poster")


def test_representative_kinds_and_journal_marks() -> None:
    assert representative_kind_of(("Representative", "artist_album"), "deezer") == "artist_album"
    assert representative_kind_of(("Representative",), "deezer") == "unspecified"
    assert representative_kind_of(("Front",), "generated") == "generated_text_cover"
    assert representative_kind_of(("Front",), "wikimedia") == "unspecified"
    assert representative_kind_of(("Front",), "deezer", _PICTURE) == "artist_photo"
    assert representative_kind_of(("Front",), "deezer", _COVER) is None
    assert cover_marker() is None
    marker = cover_marker(
        representative_kind="keyword_image",
        below_preferred={"width": 224, "height": 224, "preferred_minimum": 300},
        allow_small=True,
        source="wikimedia",
    )
    assert marker == {
        "schema": 1,
        "upgrade_wanted": True,
        "representative": True,
        "representative_kind": "keyword_image",
        "below_preferred_size": {"width": 224, "height": 224, "preferred_minimum": 300},
        "allow_small": True,
        "source": "wikimedia",
    }
    assert marker_reason(marker) == "representative_below_preferred_size"
    assert searched_kinds(["keyword_image", "artist_album"]) == ("keyword_image", "artist_album")
    with pytest.raises(ValueError):
        searched_kinds(["artist_album", "artist_album"])
    with pytest.raises(ValueError):
        searched_kinds(["generated_text_cover"])


def test_larger_renditions_of_the_same_image() -> None:
    caa = "https://coverartarchive.org/release/2a79b775-3b8f-46a0-aaad-007075363344/7"
    assert larger_renditions("coverartarchive", f"{caa}-250.jpg") == (
        f"{caa}.jpg",
        f"{caa}-1200.jpg",
        f"{caa}-500.jpg",
    )
    assert larger_renditions("coverartarchive", f"{caa}-1200.jpg") == (f"{caa}.jpg",)
    assert larger_renditions("coverartarchive", f"{caa}.jpg") == ()
    apple = "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/aa/bb/cc/source/600x600bb.jpg"
    assert larger_renditions("itunes", apple) == (
        apple.replace("600x600bb", "3000x3000bb"),
        apple.replace("600x600bb", "1200x1200bb"),
    )
    small_deezer = _COVER.replace("1000x1000", "500x500")
    assert larger_renditions("deezer", small_deezer) == (_COVER,)
    assert larger_renditions("deezer", _COVER) == ()
    assert larger_renditions("discogs", "https://i.discogs.com/x/rs:fit/h:150/w:150/y.jpeg") == ()
    assert larger_renditions("deezer", None) == ()


# ---- catalog sources ----------------------------------------------------------------------------


def test_deezer_names_the_acts_picture_albums_and_song_albums() -> None:
    client = _Client(
        [
            {
                "data": [
                    {"id": 7, "name": "Other Act", "picture_xl": _PICTURE},
                    {"id": 9, "name": "The Example Band", "picture_xl": _PICTURE},
                ]
            },
            {
                "data": [
                    {
                        "id": 101,
                        "title": "First Album",
                        "cover_xl": _COVER,
                        "release_date": "1998-05-01",
                        "record_type": "album",
                    },
                    {
                        "id": 102,
                        "title": "No Cover",
                        "cover_xl": "https://cdn-images.dzcdn.net/images/cover//1000x1000-000000-80-0-0.jpg",
                        "release_date": "1999-01-01",
                        "record_type": "album",
                    },
                ]
            },
            {
                "data": [
                    {
                        "title": "The Song",
                        "artist": {"name": "Example Band"},
                        "album": {"id": 103, "title": "Later Album", "cover_xl": _COVER},
                    },
                    {
                        "title": "The Song",
                        "artist": {"name": "Somebody Else"},
                        "album": {"id": 104, "title": "Their Album", "cover_xl": _COVER},
                    },
                ]
            },
        ],
        rate=2.0,
    )
    gateway = DeezerArtistGateway(http_client=client, cache=_Cache(), now=lambda: _NOW)  # type: ignore[arg-type]

    artist = gateway.artist("Example Band")
    assert artist is not None and artist.artist_id == 9 and artist.picture_url == _PICTURE
    albums = gateway.albums(9)
    assert [(album.album_id, album.year) for album in albums] == [(101, 1998)]
    song_albums = gateway.song_albums("Example Band", "The Song")
    assert [album.album_id for album in song_albums] == [103]
    assert artist_key("The Example Band & Friends") == "example band and friends"


def test_discogs_artist_images_need_the_token_and_match_the_act() -> None:
    with pytest.raises(ValueError, match="token"):
        DiscogsArtistImageGateway(
            http_client=_Client([]), cache=_Cache(), now=lambda: _NOW, token=""
        )  # type: ignore[arg-type]
    client = _Client(
        [
            {"results": [{"id": 5, "type": "artist", "title": "Example Band (2)"}]},
            {
                "name": "Example Band (2)",
                "images": [
                    {"type": "secondary", "uri": "https://i.discogs.com/a/second.jpeg"},
                    {"type": "primary", "uri": "https://i.discogs.com/a/first.jpeg", "width": 600},
                    {"type": "primary", "uri": "https://example.org/elsewhere.jpeg"},
                ],
            },
        ]
    )
    gateway = DiscogsArtistImageGateway(
        http_client=client,
        cache=_Cache(),
        now=lambda: _NOW,
        token="secret",  # type: ignore[arg-type]
    )

    images = gateway.artist_images("Example Band")

    assert [image.image_url for image in images] == [
        "https://i.discogs.com/a/first.jpeg",
        "https://i.discogs.com/a/second.jpeg",
    ]
    assert client.requests[0].headers["Authorization"] == "Discogs token=secret"


def test_musicbrainz_names_the_acts_wikidata_item_and_album_groups() -> None:
    mbid = "5b11f4ce-a62d-471e-81fc-a69a8278c7da"
    client = _Client(
        [
            {"artists": [{"id": mbid, "name": "Example Band", "score": 100}]},
            {
                "relations": [
                    {"type": "official homepage", "url": {"resource": "https://example.org"}},
                    {"type": "wikidata", "url": {"resource": "https://www.wikidata.org/wiki/Q42"}},
                ]
            },
            {
                "release-groups": [
                    {
                        "id": "11111111-1111-1111-1111-111111111111",
                        "title": "Studio",
                        "first-release-date": "1991-02",
                        "primary-type": "Album",
                        "secondary-types": [],
                    },
                    {"id": "not-a-uuid", "title": "Broken"},
                ]
            },
            ProviderHttpError("HTTP 404", status=404, retryable=False),
        ]
    )
    gateway = MusicBrainzArtistGateway(http_client=client, cache=_Cache(), now=lambda: _NOW)  # type: ignore[arg-type]

    artist = gateway.artist("Example Band")
    assert artist is not None and artist.artist_id == mbid
    assert gateway.wikidata_item(mbid) == "Q42"
    groups = gateway.release_groups(mbid)
    assert [(group.title, group.year) for group in groups] == [("Studio", 1991)]
    # A missing artist page is an empty answer, cached.
    assert gateway.wikidata_item("22222222-2222-2222-2222-222222222222") is None
    with pytest.raises(ValueError, match="one request per second"):
        MusicBrainzArtistGateway(
            http_client=_Client([], rate=2.0), cache=_Cache(), now=lambda: _NOW
        )  # type: ignore[arg-type]
