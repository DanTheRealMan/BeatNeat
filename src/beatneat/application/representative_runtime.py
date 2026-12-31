"""Production construction of representative cover discovery (0.7.86).

Every source goes through the process-wide provider plumbing the other gateways use: the shared
rate limiter of its provider (Deezer at its own rate, at most 2 per second; MusicBrainz at its
rate or the mirror's; Discogs, Wikidata and Wikimedia Commons at most 1 per second), the shared
circuit breaker and single-flight coalescer, the transactional provider cache and the shared
validated-image memory cache. No new key: Wikidata and Commons need none, Discogs uses the stored
token (its artist images are skipped without it).

With online lookups off only the generated text cover is offered (when its setting is on).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from beatneat.application.artwork_service import ArtworkImageGateway
from beatneat.application.lookup_consent import saved_consent
from beatneat.application.provider_runtime import (
    TransactionalProviderCache,
    _discogs_token,
    _shared_circuit_breaker,
    _shared_rate_limiter,
    _shared_request_coalescer,
    _utc_now,
    create_cover_art_archive_gateway,
    deezer_http_client,
    musicbrainz_http_client,
    musicbrainz_web_service,
    representative_image_clients,
)
from beatneat.application.representative_artwork import (
    RepresentativeArtworkService,
    RepresentativePolicy,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.providers.artwork import ArtworkImageClient
from beatneat.providers.artwork_policy import (
    COVER_ART_ARCHIVE_IMAGE_POLICY,
    DEEZER_IMAGE_POLICY,
    DISCOGS_IMAGE_POLICY,
)
from beatneat.providers.generated_cover import GENERATED_PROVIDER
from beatneat.providers.http import (
    JsonHttpClient,
    RateLimiter,
    RedirectPolicy,
    RetryPolicy,
)
from beatneat.providers.outgoing import open_transport
from beatneat.providers.representative_sources import (
    DeezerArtistGateway,
    DiscogsArtistImageGateway,
    MusicBrainzArtistGateway,
)
from beatneat.providers.wikidata import WikidataGateway
from beatneat.providers.wikimedia import WikimediaCommonsGateway

_IMAGE_REQUESTS_PER_SECOND = 2.0


def representative_policy(settings: UserSettings) -> RepresentativePolicy:
    """The representative cover settings as the discovery's policy."""

    return RepresentativePolicy(
        kinds=tuple(settings.representative_cover_kinds),
        generated=settings.representative_cover_generated,
        license_filter=settings.representative_cover_license,
        preferred_minimum=settings.reviewed_cover_min_pixels,
        # 0.7.95 (ruling ck).
        tie_in=settings.representative_cover_tie_in,
        # 0.7.96 part B.
        keyword_overrides=settings.representative_cover_keyword_overrides,
        same_name_acts=settings.representative_cover_same_name_acts,
        show_posters=settings.artwork_show_posters_enabled,
    )


def build_representative_artwork_service(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    now: Callable[[], datetime] | None = None,
) -> RepresentativeArtworkService:
    """Representative cover discovery with the production gateways and image clients."""

    policy = representative_policy(settings)
    timestamp = _utc_now if now is None else now
    consent = saved_consent(session_factory, settings)
    local_clients = representative_image_clients(consent)
    if not settings.online_lookup_enabled:
        return RepresentativeArtworkService(
            policy=policy,
            image_clients={GENERATED_PROVIDER: local_clients[GENERATED_PROVIDER]},
        )
    cache = TransactionalProviderCache(session_factory)

    def json_client(service: str, name: str, rate: float) -> JsonHttpClient:
        return JsonHttpClient(
            transport=open_transport(service, consent),
            rate_limiter=_shared_rate_limiter(
                "discogs" if service == "discogs_search" else service, rate
            ),
            circuit_breaker=_shared_circuit_breaker(name, session_factory),
            request_coalescer=_shared_request_coalescer(name),
            retry_policy=RetryPolicy(max_attempts=1),
        )

    def image_client(service: str, policy_: RedirectPolicy) -> ArtworkImageClient:
        from beatneat.application.provider_runtime import _ARTWORK_IMAGE_MEMORY_CACHE

        return ArtworkImageClient(
            transport=open_transport(
                service, consent, maximum_body_bytes=25_000_000, redirect_policy=policy_
            ),
            rate_limiter=RateLimiter(requests_per_second=_IMAGE_REQUESTS_PER_SECOND),
            url_policy=policy_,
            request_timeout_seconds=10,
            memory_cache=_ARTWORK_IMAGE_MEMORY_CACHE,
        )

    deezer = (
        DeezerArtistGateway(
            http_client=deezer_http_client(session_factory, settings, now=timestamp),
            cache=cache,
            now=timestamp,
            cache_days=settings.cache_ttl_days,
        )
        if settings.deezer_enabled
        else None
    )
    musicbrainz = (
        MusicBrainzArtistGateway(
            http_client=musicbrainz_http_client(
                settings, session_factory, retry_policy=RetryPolicy(max_attempts=1)
            ),
            cache=cache,
            now=timestamp,
            cache_days=settings.cache_ttl_days,
            base_url=musicbrainz_web_service(settings).base_url,
        )
        if settings.musicbrainz_enabled
        else None
    )
    wikidata = WikidataGateway(
        http_client=json_client(
            "wikidata", "Wikidata", min(settings.provider_requests_per_second, 1.0)
        ),
        cache=cache,
        now=timestamp,
        cache_days=settings.cache_ttl_days,
    )
    commons = WikimediaCommonsGateway(
        http_client=json_client(
            "wikimedia", "Wikimedia Commons", min(settings.provider_requests_per_second, 1.0)
        ),
        cache=cache,
        now=timestamp,
        cache_days=settings.cache_ttl_days,
    )
    token = _discogs_token(settings)
    discogs = (
        DiscogsArtistImageGateway(
            http_client=json_client(
                "discogs_search", "Discogs", min(settings.provider_requests_per_second, 1.0)
            ),
            cache=cache,
            now=timestamp,
            token=token,
            cache_days=settings.cache_ttl_days,
        )
        if token and settings.discogs_search_enabled
        else None
    )
    image_clients: dict[str, ArtworkImageGateway] = {
        "coverartarchive": image_client("coverartarchive", COVER_ART_ARCHIVE_IMAGE_POLICY),
        "deezer": image_client("deezer", DEEZER_IMAGE_POLICY),
        "discogs": image_client("discogs", DISCOGS_IMAGE_POLICY),
        **local_clients,
    }
    return RepresentativeArtworkService(
        policy=policy,
        image_clients=image_clients,
        deezer=deezer,
        musicbrainz=musicbrainz,
        cover_art=create_cover_art_archive_gateway(session_factory, settings, now=now)
        if settings.musicbrainz_enabled
        else None,
        wikidata=wikidata if settings.musicbrainz_enabled else None,
        commons=commons,
        discogs=discogs,
    )


def build_source_year_lookup(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    now: Callable[[], datetime] | None = None,
) -> Callable[[str], int | None] | None:
    """0.7.96 (ruling cp): the first year of a film, TV series or radio show from Wikidata, or
    None when online lookups are off."""

    if not settings.online_lookup_enabled:
        return None
    timestamp = _utc_now if now is None else now
    gateway = WikidataGateway(
        http_client=JsonHttpClient(
            transport=open_transport("wikidata", saved_consent(session_factory, settings)),
            rate_limiter=_shared_rate_limiter(
                "wikidata", min(settings.provider_requests_per_second, 1.0)
            ),
            circuit_breaker=_shared_circuit_breaker("Wikidata", session_factory),
            request_coalescer=_shared_request_coalescer("Wikidata"),
            retry_policy=RetryPolicy(max_attempts=1),
        ),
        cache=TransactionalProviderCache(session_factory),
        now=timestamp,
        cache_days=settings.cache_ttl_days,
    )
    return gateway.source_first_year


__all__ = [
    "build_representative_artwork_service",
    "build_source_year_lookup",
    "representative_policy",
]
