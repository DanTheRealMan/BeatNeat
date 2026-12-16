"""Artist artwork uses exact identity, source-scoped images and explicit licence evidence."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from beatneat.application.artist_image_discovery import ArtistImageDiscovery
from beatneat.providers.album_artwork_sources import (
    FanartTvArtworkGateway,
    TheAudioDbArtworkGateway,
)
from beatneat.providers.artwork_policy import THEAUDIODB_ARTIST_IMAGE_POLICY
from beatneat.providers.http import HttpRequest
from beatneat.providers.representative_sources import MusicBrainzArtistGateway
from beatneat.providers.wikimedia import CommonsImage

_ARTIST = "01234567-0123-4123-8123-012345678901"
_OTHER = "01234567-0123-4123-8123-012345678902"
_FANART = f"https://assets.fanart.tv/fanart/music/{_ARTIST}/artistthumb/artist.jpg"
_AUDIO_DB = "https://www.theaudiodb.com/images/media/artist/thumb/artist.jpg"


class _Client:
    requests_per_second = 1.0

    def __init__(self, *responses: dict[str, object]) -> None:
        self.responses = iter(responses)
        self.requests: list[HttpRequest] = []

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        return next(self.responses)


class _Cache:
    def get(self, **kwargs: Any) -> None:
        return None

    def upsert(self, **kwargs: Any) -> None:
        pass


class _Credentials:
    def resolve(self, reference: str) -> str:
        assert reference == "fixture-reference"
        return "fixture"


def _params(client: _Client) -> dict[str, Any]:
    return {
        "http_client": client,
        "cache": _Cache(),
        "now": lambda: datetime(2026, 1, 1, tzinfo=UTC),
        "cache_days": 30,
    }


def test_musicbrainz_needs_exact_artist_and_unambiguous_wikidata_relation() -> None:
    relations = [
        {"type": "wikidata", "url": {"resource": "https://www.wikidata.org/wiki/Q12"}},
        {"type": "wikidata", "url": {"resource": "https://www.wikidata.org/wiki/Q34"}},
    ]
    client = _Client(
        {"id": _OTHER, "name": "Same Name", "relations": relations},
        {"id": _ARTIST, "name": "Same Name", "relations": relations},
        {"id": _ARTIST, "name": "Same Name", "relations": relations[:1]},
    )
    gateway = MusicBrainzArtistGateway(**_params(client))
    assert gateway.artwork_artist(_ARTIST) is None
    ambiguous = gateway.artwork_artist(_ARTIST)
    exact = gateway.artwork_artist(_ARTIST)
    assert ambiguous is not None and ambiguous.wikidata_item is None
    assert exact is not None and exact.wikidata_item == "Q12"
    assert f"/artist/{_ARTIST}?" in client.requests[0].url


def test_fanart_rejects_mismatched_artist_and_never_labels_copyright_as_licence() -> None:
    row = {
        "id": "1",
        "url": _FANART,
        "copyright": "Fixture Photographer",
        "copyright_link": "https://example.test/photo",
    }
    client = _Client(
        {"mbid_id": _OTHER, "artistthumb": [row]},
        {
            "mbid_id": _ARTIST,
            "artistthumb": [
                row,
                {**row, "url": _FANART.replace(_ARTIST, _OTHER)},
                {**row, "url": _FANART.replace("artistthumb", "albumcover")},
                {**row, "url": "https://127.0.0.1/secret"},
            ],
        },
    )
    gateway = FanartTvArtworkGateway(
        credentials=_Credentials(), credential_reference="fixture-reference", **_params(client)
    )
    assert gateway.artist_artwork(_ARTIST) == ()
    (image,) = gateway.artist_artwork(_ARTIST)
    assert image.artist_id == _ARTIST
    assert image.image_url == _FANART
    assert image.thumbnail_url == _FANART.replace("/fanart/", "/preview/")
    assert image.license_name is None
    assert image.author == "Fixture Photographer"
    assert image.original_source_url == "https://example.test/photo"
    assert "source=musicbrainz" in client.requests[-1].url


def test_audiodb_rejects_wrong_mbid_and_keeps_licence_and_credit() -> None:
    row = {
        "idArtist": "7",
        "strMusicBrainzID": _ARTIST,
        "strArtistThumb": _AUDIO_DB,
        "strCreativeCommons": "Yes",
        "strCreativeCommonsAttribution": "Fixture Photographer",
    }
    client = _Client(
        {"artists": [{**row, "strMusicBrainzID": _OTHER}]},
        {"artists": [row]},
        {"artists": [{**row, "strCreativeCommons": "No"}]},
    )
    gateway = TheAudioDbArtworkGateway(
        credentials=_Credentials(), credential_reference="fixture-reference", **_params(client)
    )
    assert gateway.artist_artwork(_ARTIST) == ()
    (licensed,) = gateway.artist_artwork(_ARTIST)
    assert licensed.license_name == "Creative Commons (terms unspecified)"
    assert licensed.author == "Fixture Photographer"
    assert licensed.source_url.endswith("/artist/7")
    (unknown,) = gateway.artist_artwork(_ARTIST)
    assert unknown.license_name is None
    assert "artist-mb.php?i=" + _ARTIST in client.requests[-1].url
    assert THEAUDIODB_ARTIST_IMAGE_POLICY.permits(_AUDIO_DB)
    assert not THEAUDIODB_ARTIST_IMAGE_POLICY.permits(_AUDIO_DB.replace("artist/thumb", "album"))
    assert not THEAUDIODB_ARTIST_IMAGE_POLICY.permits(_AUDIO_DB.replace("www.", "private."))


def test_commons_is_opt_in_and_only_linked_images_are_offered() -> None:
    artist = {
        "id": _ARTIST,
        "name": "Same Name",
        "relations": [
            {"type": "wikidata", "url": {"resource": "https://www.wikidata.org/wiki/Q12"}}
        ],
    }
    mb = MusicBrainzArtistGateway(**_params(_Client(artist, artist)))
    linked = CommonsImage(
        title="File:Fixture Portrait.jpg",
        image_url="https://thumb.wikimedia.org/wikipedia/commons/a/ab/Fixture_Portrait.jpg",
        original_url="https://upload.wikimedia.org/wikipedia/commons/a/ab/Fixture_Portrait.jpg",
        width=600,
        height=600,
        original_width=1200,
        original_height=1200,
        mime="image/jpeg",
        description_url="https://commons.wikimedia.org/wiki/File:Fixture_Portrait.jpg",
        license_class="attribution",
        license_name="CC BY 4.0",
        license_url="https://creativecommons.org/licenses/by/4.0/",
        author="Fixture Photographer",
        attribution_required=True,
    )

    class Wikidata:
        def entity_image_files(self, entity_id: str, **kwargs: Any) -> tuple[str, ...]:
            assert entity_id == "Q12"
            calls.append(entity_id)
            return ("Fixture_Portrait.jpg", "Restricted.jpg", "Unstated.jpg")

    class Commons:
        def file_images(self, files: tuple[str, ...], **kwargs: Any) -> tuple[CommonsImage, ...]:
            from dataclasses import replace

            assert "Fixture_Portrait.jpg" in files
            return (
                linked,
                replace(linked, title="File:Unrelated.jpg"),
                replace(
                    linked,
                    title="File:Restricted.jpg",
                    license_class="non_free",
                    license_name="Fair use",
                ),
                replace(
                    linked, title="File:Unstated.jpg", license_class="unknown", license_name=None
                ),
            )

    calls: list[str] = []
    off = ArtistImageDiscovery(mb, catalogs={}, clients={})
    on = ArtistImageDiscovery(mb, catalogs={}, clients={}, wikidata=Wikidata(), commons=Commons())
    assert off.discover(_ARTIST).images == ()
    assert calls == []
    results = on.discover(_ARTIST)
    image, restricted, unstated = results.images
    assert calls == ["Q12"]
    assert image.license_name == "CC BY 4.0"
    assert image.author == "Fixture Photographer"
    assert image.image_url == linked.original_url
    assert image.thumbnail_url == linked.image_url
    assert results.original_dimensions[image.selection_id] == (1200, 1200)
    assert restricted.license_label == "Fair use"
    assert restricted.license_restricted
    assert unstated.license_label == "Licence not stated"
    assert not unstated.license_restricted
