"""Discover artist portraits from exact MusicBrainz-linked sources."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from beatneat.application.lookup_consent import saved_consent
from beatneat.application.provider_runtime import (
    _ARTWORK_IMAGE_MEMORY_CACHE,
    _ARTWORK_IMAGE_REQUESTS_PER_SECOND,
    TransactionalProviderCache,
    _shared_circuit_breaker,
    _shared_rate_limiter,
    _shared_request_coalescer,
    _utc_now,
    configure_shared_providers,
    musicbrainz_http_client,
    musicbrainz_web_service,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.domain.release_identity import canonical_uuid
from beatneat.providers.album_artwork_sources import (
    FanartTvArtworkGateway,
    TheAudioDbArtworkGateway,
)
from beatneat.providers.artist_images import ArtistImage
from beatneat.providers.artwork import ArtworkImageBytes, ArtworkImageClient
from beatneat.providers.artwork_policy import (
    FANART_TV_ARTIST_IMAGE_POLICY,
    THEAUDIODB_ARTIST_IMAGE_POLICY,
)
from beatneat.providers.credentials import SecureCredentialResolver
from beatneat.providers.http import (
    JsonHttpClient,
    RateLimiter,
    RedirectPolicy,
    RetryPolicy,
)
from beatneat.providers.outgoing import open_transport
from beatneat.providers.representative_sources import (
    MusicBrainzArtistGateway,
    MusicBrainzArtworkArtist,
)
from beatneat.providers.wikidata import WikidataGateway
from beatneat.providers.wikimedia import (
    WIKIMEDIA_IMAGE_POLICY,
    CommonsImage,
    WikimediaCommonsGateway,
)

MAX_ARTIST_IMAGE_BYTES = 10_000_000
MAX_ARTIST_THUMBNAIL_BYTES = 2_000_000


class _ArtistCatalog(Protocol):
    def artist_artwork(
        self, artist_id: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[ArtistImage, ...]: ...


class _WikidataImages(Protocol):
    def entity_image_files(
        self, entity_id: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[str, ...]: ...


class _CommonsImages(Protocol):
    def file_images(
        self, file_names: Sequence[str], *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[CommonsImage, ...]: ...


@dataclass(frozen=True, slots=True)
class ArtistImageResults:
    artist: MusicBrainzArtworkArtist
    images: tuple[ArtistImage, ...]
    unavailable_sources: tuple[str, ...]
    original_dimensions: Mapping[str, tuple[int, int]] = field(
        default_factory=dict, compare=False, hash=False
    )

    def select(self, selection_id: str) -> ArtistImage:
        for image in self.images:
            if image.selection_id == selection_id:
                return image
        raise ValueError("Search again and select a current image for this MusicBrainz artist.")


class ArtistImageDiscovery:
    def __init__(
        self,
        musicbrainz: MusicBrainzArtistGateway,
        *,
        catalogs: Mapping[str, _ArtistCatalog],
        clients: Mapping[str, ArtworkImageClient],
        wikidata: _WikidataImages | None = None,
        commons: _CommonsImages | None = None,
    ) -> None:
        self._musicbrainz = musicbrainz
        self._catalogs = catalogs
        self._clients = clients
        self._wikidata = wikidata
        self._commons = commons

    def discover(
        self, artist_id: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> ArtistImageResults:
        identity = canonical_uuid(artist_id)
        if identity is None:
            raise ValueError("Choose an exact MusicBrainz artist ID.")
        artist = self._musicbrainz.artwork_artist(identity, is_cancelled=is_cancelled)
        if artist is None:
            raise ValueError("MusicBrainz did not return that exact artist ID.")
        images: list[ArtistImage] = []
        unavailable: list[str] = []
        for provider, catalog in self._catalogs.items():
            try:
                images.extend(catalog.artist_artwork(identity, is_cancelled=is_cancelled))
            except (RuntimeError, ValueError):
                if is_cancelled is not None and is_cancelled():
                    raise
                unavailable.append(provider)
        commons: dict[ArtistImage, tuple[int, int]] = {}
        try:
            commons = self._commons_artwork(artist, is_cancelled)
        except (RuntimeError, ValueError):
            if is_cancelled is not None and is_cancelled():
                raise
            unavailable.append("wikimedia")
        images.extend(commons)
        return ArtistImageResults(
            artist,
            tuple(dict.fromkeys(images)),
            tuple(unavailable),
            {image.selection_id: dimensions for image, dimensions in commons.items()},
        )

    def _commons_artwork(
        self, artist: MusicBrainzArtworkArtist, is_cancelled: Callable[[], bool] | None
    ) -> dict[ArtistImage, tuple[int, int]]:
        if artist.wikidata_item is None or self._wikidata is None or self._commons is None:
            return {}
        files = self._wikidata.entity_image_files(artist.wikidata_item, is_cancelled=is_cancelled)
        titles = {_file_name(file) for file in files}
        return {
            ArtistImage.from_commons(artist.artist_id, image): (
                image.original_width,
                image.original_height,
            )
            for image in self._commons.file_images(files, is_cancelled=is_cancelled)
            if _file_name(image.title) in titles
        }

    def image(
        self, candidate: ArtistImage, *, thumbnail: bool, use_cache: bool = True
    ) -> ArtworkImageBytes:
        gateway = self._clients.get(candidate.provider)
        if gateway is None:
            raise ValueError("This artist image source is unavailable.")
        return gateway.fetch(
            candidate.thumbnail_url if thumbnail else candidate.image_url,
            maximum_bytes=MAX_ARTIST_THUMBNAIL_BYTES if thumbnail else MAX_ARTIST_IMAGE_BYTES,
            use_cache=use_cache,
        )


def _file_name(value: str) -> str:
    return unicodedata.normalize("NFC", value.removeprefix("File:").replace("_", " "))


def build_artist_image_discovery(
    session_factory: SessionFactory, settings: UserSettings, *, include_wikimedia: bool
) -> ArtistImageDiscovery:
    if not settings.online_lookup_enabled or not settings.musicbrainz_enabled:
        raise ValueError("Enable online lookups and MusicBrainz to find artist images.")
    configure_shared_providers(settings)
    cache = TransactionalProviderCache(session_factory)
    consent = saved_consent(session_factory, settings)

    def json_client(service: str, provider: str, limit: float = 1.0) -> JsonHttpClient:
        return JsonHttpClient(
            transport=open_transport(service, consent),
            rate_limiter=_shared_rate_limiter(
                provider, min(settings.provider_requests_per_second, limit)
            ),
            circuit_breaker=_shared_circuit_breaker(provider, session_factory),
            request_coalescer=_shared_request_coalescer(provider),
            retry_policy=RetryPolicy(max_attempts=1),
        )

    def image_client(service: str, policy: RedirectPolicy) -> ArtworkImageClient:
        return ArtworkImageClient(
            transport=open_transport(
                service,
                consent,
                maximum_body_bytes=MAX_ARTIST_IMAGE_BYTES,
                redirect_policy=policy if policy is WIKIMEDIA_IMAGE_POLICY else None,
            ),
            rate_limiter=RateLimiter(requests_per_second=_ARTWORK_IMAGE_REQUESTS_PER_SECOND),
            url_policy=policy,
            request_timeout_seconds=10,
            memory_cache=_ARTWORK_IMAGE_MEMORY_CACHE,
        )

    musicbrainz = MusicBrainzArtistGateway(
        http_client=musicbrainz_http_client(
            settings, session_factory, retry_policy=RetryPolicy(max_attempts=1)
        ),
        base_url=musicbrainz_web_service(settings).base_url,
        cache=cache,
        now=_utc_now,
        cache_days=settings.cache_ttl_days,
    )
    resolver = SecureCredentialResolver()
    catalogs: dict[str, _ArtistCatalog] = {}
    clients: dict[str, ArtworkImageClient] = {}
    if settings.fanarttv_enabled and settings.fanarttv_credential_ref:
        catalogs["fanarttv"] = FanartTvArtworkGateway(
            http_client=json_client("fanarttv", "Fanart.tv"),
            credentials=resolver,
            credential_reference=settings.fanarttv_credential_ref,
            cache=cache,
            now=_utc_now,
            cache_days=settings.cache_ttl_days,
        )
        clients["fanarttv"] = image_client("fanarttv", FANART_TV_ARTIST_IMAGE_POLICY)
    if settings.theaudiodb_enabled and settings.theaudiodb_credential_ref:
        catalogs["theaudiodb"] = TheAudioDbArtworkGateway(
            http_client=json_client("theaudiodb", "TheAudioDB"),
            credentials=resolver,
            credential_reference=settings.theaudiodb_credential_ref,
            cache=cache,
            now=_utc_now,
            cache_days=settings.cache_ttl_days,
        )
        clients["theaudiodb"] = image_client("theaudiodb", THEAUDIODB_ARTIST_IMAGE_POLICY)
    if not include_wikimedia:
        return ArtistImageDiscovery(musicbrainz, catalogs=catalogs, clients=clients)
    clients["wikimedia"] = image_client("wikimedia", WIKIMEDIA_IMAGE_POLICY)
    return ArtistImageDiscovery(
        musicbrainz,
        catalogs=catalogs,
        clients=clients,
        wikidata=WikidataGateway(
            http_client=json_client("wikidata", "Wikidata"),
            cache=cache,
            now=_utc_now,
            cache_days=settings.cache_ttl_days,
        ),
        commons=WikimediaCommonsGateway(
            http_client=json_client("wikimedia", "Wikimedia Commons"),
            cache=cache,
            now=_utc_now,
            cache_days=settings.cache_ttl_days,
            thumb_width=500,
        ),
    )
