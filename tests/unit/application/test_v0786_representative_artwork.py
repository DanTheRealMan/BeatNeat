"""0.7.86: representative cover discovery (application/representative_artwork.py).

The requirement: for tracks for which no cover exists, look up an image
representative of the title, album or artist. Fake gateways and image clients; no network.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from io import BytesIO
from typing import Any

import pytest
from PIL import Image, ImageDraw

from beatneat.application.representative_artwork import (
    RepresentativeArtworkService,
    RepresentativePolicy,
    RepresentativeQuery,
)
from beatneat.providers.artwork import ArtworkImageBytes, validate_artwork_bytes
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.generated_cover import GeneratedCoverImageClient
from beatneat.providers.representative_sources import (
    DeezerAlbum,
    DeezerArtist,
    DiscogsArtistImage,
    MusicBrainzArtist,
    MusicBrainzReleaseGroup,
)
from beatneat.providers.wikimedia import CommonsImage

_UPLOAD = "https://upload.wikimedia.org/wikipedia/commons"


def _picture(size: int, color: str) -> bytes:
    image = Image.new("RGB", (size, size), "white")
    ImageDraw.Draw(image).rectangle((0, 0, size // 2, size), fill=color)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _pattern(size: int, seed: str) -> bytes:
    """A picture of its own for every address (distinct perceptual hashes)."""

    import hashlib

    digest = hashlib.sha256(seed.encode()).digest()
    image = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(image)
    cell = size // 8
    for row in range(8):
        for column in range(8):
            shade = digest[(row * 8 + column) % 32] ^ (row * 37 + column * 11)
            draw.rectangle(
                (column * cell, row * cell, (column + 1) * cell, (row + 1) * cell), fill=shade % 256
            )
    buffer = BytesIO()
    image.convert("RGB").save(buffer, format="PNG")
    return buffer.getvalue()


class _Images:
    """An image client answering every URL with a picture of a known size."""

    def __init__(self, sizes: dict[str, int] | None = None, failing: set[str] | None = None):
        self.sizes = sizes or {}
        self.failing = failing or set()
        self.fetched: list[str] = []

    def fetch(
        self, url: str, *, maximum_bytes: int, is_cancelled: Callable[[], bool] | None = None
    ) -> ArtworkImageBytes:
        self.fetched.append(url)
        if url in self.failing:
            raise OSError("unreachable")
        data = _pattern(self.sizes.get(url, 600), url)
        return validate_artwork_bytes(url=url, content_type="image/png", data=data, final_url=url)


def _deezer_cover(name: str) -> str:
    return f"https://cdn-images.dzcdn.net/images/cover/{name * 32}/1000x1000-000000-80-0-0.jpg"


class _Deezer:
    def __init__(self) -> None:
        self.picture = (
            "https://cdn-images.dzcdn.net/images/artist/"
            + "c" * 32
            + "/1000x1000-000000-80-0-0.jpg"
        )

    def artist(self, name: str, *, is_cancelled: Any = None) -> DeezerArtist | None:
        return (
            DeezerArtist(9, "Example Band", self.picture) if "example" in name.casefold() else None
        )

    def albums(self, artist_id: int, *, is_cancelled: Any = None) -> tuple[DeezerAlbum, ...]:
        return (
            DeezerAlbum(1, "Debut", _deezer_cover("1"), "1985-01-01", "album"),
            DeezerAlbum(2, "Middle Years", _deezer_cover("2"), "1994-06-01", "album"),
            DeezerAlbum(3, "Greatest Hits", _deezer_cover("3"), "1995-01-01", "album"),
            DeezerAlbum(4, "Late Work", _deezer_cover("4"), "2010-01-01", "album"),
            DeezerAlbum(5, "A Single", _deezer_cover("5"), "1994-02-01", "single"),
        )

    def song_albums(
        self, artist: str, title: str, *, is_cancelled: Any = None
    ) -> tuple[DeezerAlbum, ...]:
        return (DeezerAlbum(4, "Late Work", _deezer_cover("4"), None, None, "Example Band"),)


class _MusicBrainz:
    def artist(self, name: str, *, is_cancelled: Any = None) -> MusicBrainzArtist | None:
        return MusicBrainzArtist("5b11f4ce-a62d-471e-81fc-a69a8278c7da", "Example Band", 100)

    def wikidata_item(self, artist_id: str, *, is_cancelled: Any = None) -> str | None:
        return "Q42"

    def release_groups(
        self, artist_id: str, *, is_cancelled: Any = None
    ) -> tuple[MusicBrainzReleaseGroup, ...]:
        return (
            MusicBrainzReleaseGroup(
                "11111111-1111-1111-1111-111111111111", "Middle Years", "1994", "Album"
            ),
            MusicBrainzReleaseGroup(
                "22222222-2222-2222-2222-222222222222", "Live!", "1994", "Album", ("Live",)
            ),
        )


class _CoverArt:
    def release_group_artwork(
        self, release_group_id: str, *, is_cancelled: Any = None
    ) -> tuple[CoverArtImage, ...]:
        url = f"https://coverartarchive.org/release/{release_group_id}/77.jpg"
        return (
            CoverArtImage(
                image_id=77,
                image_url=url,
                thumbnail_urls=(("500", url.replace("77.jpg", "77-500.jpg")),),
                types=("Front",),
                front=True,
                back=False,
                approved=True,
                comment=None,
            ),
        )


class _Wikidata:
    def entity_image_files(self, entity_id: str, *, is_cancelled: Any = None) -> tuple[str, ...]:
        return ("Example Band live.jpg",)


def _commons_image(
    title: str, *, license_class: str = "share_alike", size: int = 1280, rank: int = 1
) -> CommonsImage:
    name = title.replace(" ", "_")
    return CommonsImage(
        title=f"File:{title}",
        image_url=f"{_UPLOAD}/thumb/a/ab/{name}/1280px-{name}",
        width=size,
        height=size,
        original_url=f"{_UPLOAD}/a/ab/{name}",
        original_width=size,
        original_height=size,
        mime="image/jpeg",
        description_url=f"https://commons.wikimedia.org/wiki/File:{name}",
        license_class=license_class,  # type: ignore[arg-type]
        license_name="CC BY-SA 4.0" if license_class == "share_alike" else "Public domain",
        author="Ann Example",
        attribution_required=license_class != "public_domain",
        rank=rank,
    )


class _Commons:
    def __init__(self) -> None:
        self.searched: list[str] = []

    def search_images(
        self, query: str, *, limit: int = 8, is_cancelled: Any = None
    ) -> tuple[CommonsImage, ...]:
        self.searched.append(query)
        return (
            _commons_image(f"{query} small", size=200, rank=1),
            _commons_image(f"{query} photo", rank=2),
            _commons_image(f"{query} public", license_class="public_domain", rank=3),
        )

    def file_images(self, file_names: Any, *, is_cancelled: Any = None) -> tuple[CommonsImage, ...]:
        return (_commons_image("Example Band live"),)


class _Discogs:
    def artist_images(
        self, name: str, *, is_cancelled: Any = None
    ) -> tuple[DiscogsArtistImage, ...]:
        return (
            DiscogsArtistImage(
                5, "Example Band", "https://i.discogs.com/a/band.jpeg", 600, 600, True, 0
            ),
        )


def _service(
    policy: RepresentativePolicy | None = None, images: _Images | None = None, **sources: Any
) -> RepresentativeArtworkService:
    client = images or _Images(
        {f"{_UPLOAD}/thumb/a/ab/{q}_small/1280px-{q}_small": 200 for q in ("wedding", "pipe_organ")}
    )
    defaults: dict[str, Any] = {
        "deezer": _Deezer(),
        "musicbrainz": _MusicBrainz(),
        "cover_art": _CoverArt(),
        "wikidata": _Wikidata(),
        "commons": _Commons(),
        "discogs": _Discogs(),
    }
    defaults.update(sources)
    return RepresentativeArtworkService(
        policy=policy or RepresentativePolicy(),
        image_clients={
            "deezer": client,
            "coverartarchive": client,
            "wikimedia": client,
            "discogs": client,
            "generated": GeneratedCoverImageClient(),
        },
        **defaults,
    )


def test_candidates_come_in_kind_order_nearest_first_and_are_never_originals() -> None:
    discovery = _service().discover(
        RepresentativeQuery(title="The Song", artist="Example Band", album="Lost Tape", date="1993")
    )

    kinds = [item.kind for item in discovery.candidates]
    assert kinds == sorted(
        kinds, key=["artist_album", "artist_photo", "keyword_image", "generated_text_cover"].index
    )
    assert kinds[-1] == "generated_text_cover" and kinds.count("generated_text_cover") == 1
    for item in discovery.candidates:
        image = item.candidate.image
        assert image.types[0] == "Representative" and image.front is False
        assert item.candidate.thumbnail is not None
    albums = [item for item in discovery.candidates if item.kind == "artist_album"]
    # The album that carries the song ranks first, then the album closest to 1993; the hits
    # collection and the live album are never offered.
    assert albums[0].title == "Late Work" and albums[0].carries_song
    assert albums[1].title == "Middle Years" and albums[1].year == 1994
    assert "Greatest Hits" not in {item.title for item in albums}
    assert "Live!" not in {item.title for item in albums}
    assert len(albums) <= 4
    photos = [item for item in discovery.candidates if item.kind == "artist_photo"]
    assert [item.source for item in photos] == ["wikidata", "deezer", "discogs"]
    assert photos[0].license_class == "share_alike" and photos[0].attribution
    assert discovery.context_id.startswith("representative:")
    assert {outcome.source for outcome in discovery.source_outcomes} >= {
        "Deezer artist",
        "MusicBrainz artist",
        "Wikimedia Commons",
        "Generated text cover",
    }


def test_keyword_images_follow_the_words_and_the_licence_filter() -> None:
    commons = _Commons()
    service = _service(
        RepresentativePolicy(kinds=("keyword_image",), license_filter="public_domain"),
        commons=commons,
    )

    discovery = service.discover(
        RepresentativeQuery(title="Wedding March", album="Wedding March, Processional")
    )

    assert commons.searched[:2] == ["wedding", "pipe organ"]
    keyword = [item for item in discovery.candidates if item.kind == "keyword_image"]
    assert keyword and all(item.license_class == "public_domain" for item in keyword)
    assert keyword[0].query == "wedding"
    assert discovery.keywords.themes[:2] == ("wedding", "organ")


def test_a_larger_candidate_ranks_before_a_smaller_one_of_its_kind() -> None:
    discovery = _service(RepresentativePolicy(kinds=("keyword_image",), generated=False)).discover(
        RepresentativeQuery(album="Easter Party Music")
    )

    keyword = [item for item in discovery.candidates if item.kind == "keyword_image"]
    sizes = [item.short_side for item in keyword]
    assert sizes and sizes[0] is not None and sizes[0] >= 300
    assert all(item.kind != "generated_text_cover" for item in discovery.candidates)


def test_various_artists_has_no_act_to_search_and_failures_are_outcomes() -> None:
    images = _Images(failing={"https://i.discogs.com/a/band.jpeg"})
    service = _service(images=images)

    various = service.discover(
        RepresentativeQuery(album="Christmas Party", album_artist="Various Artists")
    )
    assert {item.kind for item in various.candidates} <= {"keyword_image", "generated_text_cover"}
    assert any(outcome.state == "no_match" for outcome in various.source_outcomes)

    discovery = service.discover(RepresentativeQuery(artist="Example Band", title="The Song"))
    assert "discogs" not in {item.source for item in discovery.candidates}
    assert any(
        outcome.state == "failed" and "previews" in outcome.source
        for outcome in discovery.source_outcomes
    )


def test_a_kind_subset_and_a_broken_source() -> None:
    class _Broken:
        def artist(self, *_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError("Deezer is down")

    service = _service(deezer=_Broken())
    discovery = service.discover(
        RepresentativeQuery(artist="Example Band", title="The Song"),
        kinds=["artist_album", "generated_text_cover"],
    )
    assert discovery.kinds == ("artist_album", "generated_text_cover")
    assert {item.kind for item in discovery.candidates} <= {"artist_album", "generated_text_cover"}
    assert any(
        outcome.source == "Deezer artist" and outcome.state == "failed"
        for outcome in discovery.source_outcomes
    )
    with pytest.raises(ValueError, match="Unknown representative cover kinds"):
        service.discover(RepresentativeQuery(album="X"), kinds=["poster"])


def test_offline_only_the_generated_cover_is_offered() -> None:
    service = RepresentativeArtworkService(
        policy=RepresentativePolicy(), image_clients={"generated": GeneratedCoverImageClient()}
    )
    discovery = service.discover(
        RepresentativeQuery(album="CRHP XI Musical Selections", artist="Tom Dorff", date="2009")
    )
    assert [item.kind for item in discovery.candidates] == ["generated_text_cover"]
    generated = discovery.candidates[0]
    assert generated.generated and generated.title == "CRHP XI Musical Selections"
    assert generated.candidate.image.image_url.startswith("mp3gen:text-cover/v1/")
    artwork = discovery.artwork_discovery()
    assert artwork.context_id == discovery.context_id and len(artwork.candidates) == 1


def test_a_query_needs_some_text_and_the_policy_is_validated() -> None:
    with pytest.raises(ValueError, match="title, an artist or an album"):
        RepresentativeQuery(date="1999")
    with pytest.raises(ValueError):
        RepresentativePolicy(kinds=("generated_text_cover",))
    with pytest.raises(ValueError):
        RepresentativePolicy(license_filter="any")
    assert RepresentativePolicy(generated=False).ordered_kinds() == (
        "artist_album",
        "artist_photo",
        "keyword_image",
    )
    assert (
        RepresentativeQuery(artist="Various Artists", album_artist="Example Band").act
        == "Example Band"
    )


def test_the_acts_related_album_ranks_first_and_collections_give_way() -> None:
    """A live measurement: Bob Wills' 2014 "100 Golden Greats" led for a 1997
    release, and The Hit Crew's own Christmas album was not preferred for its Christmas disc."""

    class _Act(_Deezer):
        def albums(self, artist_id: int, *, is_cancelled: Any = None) -> tuple[DeezerAlbum, ...]:
            return (
                DeezerAlbum(
                    11, "100 Golden Greats (Remastered)", _deezer_cover("a"), "1998-01-01", "album"
                ),
                DeezerAlbum(12, "Electronica", _deezer_cover("b"), "1997-01-01", "album"),
                DeezerAlbum(
                    13, "Drew's Famous Christmas Party", _deezer_cover("c"), "1990-01-01", "album"
                ),
            )

        def song_albums(self, *_args: Any, **_kwargs: Any) -> tuple[DeezerAlbum, ...]:
            return ()

    discovery = _service(
        RepresentativePolicy(kinds=("artist_album",), generated=False),
        deezer=_Act(),
        musicbrainz=None,
    ).discover(
        RepresentativeQuery(
            album="Music For My 1st Christmas", artist="Example Hit Crew", date="1997"
        )
    )

    titles = [item.title for item in discovery.candidates]
    assert titles[:2] == ["Drew's Famous Christmas Party", "Electronica"]
    assert "100 Golden Greats (Remastered)" not in titles
    assert "also names christmas" in discovery.candidates[0].reason

    class _OnlyCollections(_Act):
        def albums(self, artist_id: int, *, is_cancelled: Any = None) -> tuple[DeezerAlbum, ...]:
            return (
                DeezerAlbum(11, "100 Golden Greats", _deezer_cover("a"), "1998-01-01", "album"),
            )

    only = _service(
        RepresentativePolicy(kinds=("artist_album",), generated=False),
        deezer=_OnlyCollections(),
        musicbrainz=None,
    ).discover(RepresentativeQuery(album="Lost Tape", artist="Example Band"))
    assert [item.title for item in only.candidates] == ["100 Golden Greats"]


def test_the_same_picture_is_offered_once() -> None:
    """A live measurement: Deezer's picture of Bob Wills is the front of one of his
    albums; it is offered once, as the album."""

    class _SameImages(_Images):
        def fetch(self, url: str, **kwargs: Any) -> ArtworkImageBytes:  # type: ignore[override]
            data = _pattern(600, "one picture")
            return validate_artwork_bytes(
                url=url, content_type="image/png", data=data, final_url=url
            )

    discovery = _service(
        RepresentativePolicy(kinds=("artist_album", "artist_photo"), generated=False),
        images=_SameImages(),
        musicbrainz=None,
        discogs=None,
    ).discover(RepresentativeQuery(artist="Example Band", title="The Song"))

    assert [item.kind for item in discovery.candidates] == ["artist_album"]


class _ShowCommons(_Commons):
    def __init__(self, *, supported: bool = True) -> None:
        super().__init__()
        self.supported = supported
        self.poster_searches: list[str] = []

    def search_show_posters(
        self, query: str, *, is_cancelled: Any = None
    ) -> tuple[CommonsImage, ...]:
        self.poster_searches.append(query)
        expected = _commons_image(
            "Example Band - Lantern Hall - 1993-04-11 poster.png", license_class="public_domain"
        )
        return (expected,) if self.supported else (replace(expected, license_class="non_free"),)


@pytest.mark.parametrize("supported", [True, False])
def test_manual_show_search_prefers_a_licensed_poster_then_the_closest_album(
    supported: bool,
) -> None:
    commons = _ShowCommons(supported=supported)
    service = _service(RepresentativePolicy(show_posters=True), commons=commons)
    query = RepresentativeQuery(
        title="The Song",
        artist="Example Band",
        album="1993-04-11 Lantern Hall",
        date="2010",
    )

    result = service.discover(query)

    assert commons.poster_searches == ['"Example Band" "Lantern Hall" 1993 poster']
    assert result.candidates[0].kind == ("show_poster" if supported else "artist_album")
    fallback = next(item for item in result.candidates if item.kind == "artist_album")
    assert fallback.year == 1994
    kinds = [item.kind for item in result.candidates]
    assert kinds.index("artist_album") < kinds.index("generated_text_cover")
    if supported:
        candidate = result.candidates[0]
        assert candidate.license_name == "Public domain"
        assert "Wikimedia Commons" in (candidate.attribution or "")
        assert candidate.candidate.thumbnail is not None


def test_show_posters_are_opt_in_and_manual_only() -> None:
    commons = _ShowCommons()
    query = RepresentativeQuery(artist="Example Band", album="1993-04-11 Lantern Hall")
    off = _service(commons=commons)
    on = _service(RepresentativePolicy(show_posters=True), commons=commons)

    assert all(item.kind != "show_poster" for item in off.discover(query).candidates)
    assert all(
        item.kind != "show_poster"
        for item in on.discover(replace(query, allow_show_posters=False)).candidates
    )
    assert commons.poster_searches == []
