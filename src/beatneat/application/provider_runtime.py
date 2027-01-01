"""Production construction of provider-backed identification services."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from threading import Lock
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import SQLAlchemyError

from beatneat import __version__
from beatneat.application.artwork_service import (
    ArtworkCatalogGateway,
    ArtworkDiscoveryService,
    ArtworkImageGateway,
    ArtworkReleaseGroupCoverGateway,
    ContextualArtworkGateway,
)
from beatneat.application.credit_model import CreditModelPolicy
from beatneat.application.deep_research_service import DeepResearchService
from beatneat.application.discogs_proof import DiscogsProofPolicy
from beatneat.application.identification_service import IdentificationService
from beatneat.application.lookup_consent import lookups_off, saved_consent
from beatneat.application.plex_artwork import PlexArtworkGateway, PlexArtworkImageClient
from beatneat.application.plex_integration import PlexClient, PlexPathMapper
from beatneat.application.plugin_evidence import plugin_evidence_step
from beatneat.application.proposal_quality import plain_artist_similarity
from beatneat.application.release_policy import AlbumChoicePolicy
from beatneat.config import UserSettings, composer_name_list, discogs_country_names
from beatneat.db.engine import SessionFactory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import ProviderCacheRecord, ProviderCacheRepository
from beatneat.domain.placeholder_tags import generic_folder_names
from beatneat.providers.acoustid import (
    AcoustIdGateway,
    ProviderBlockedError,
    acoustid_error_reason,
    acoustid_lookup_key_identity,
    resolve_acoustid_client_key,
    resolve_acoustid_user_key,
)
from beatneat.providers.acoustid_contribution import AcoustIdContributionGateway
from beatneat.providers.acoustid_keys import application_key_configured
from beatneat.providers.acoustid_link import AcoustIdLinkGateway
from beatneat.providers.album_artwork_sources import (
    BraveArtworkGateway,
    FanartTvArtworkGateway,
    LastFmArtworkGateway,
    TheAudioDbArtworkGateway,
)
from beatneat.providers.artwork import ArtworkImageClient, ArtworkImageMemoryCache
from beatneat.providers.artwork_policy import (
    BRAVE_IMAGE_POLICY,
    COVER_ART_ARCHIVE_IMAGE_POLICY,
    DEEZER_IMAGE_POLICY,
    DISCOGS_IMAGE_POLICY,
    FANART_TV_IMAGE_POLICY,
    ITUNES_IMAGE_POLICY,
    LASTFM_IMAGE_POLICY,
    REVIEWER_FILE_PROVIDER,
    THEAUDIODB_IMAGE_POLICY,
)
from beatneat.providers.catalog_search import (
    DeezerOriginalAlbumGateway,
    DiscogsOriginalAlbumGateway,
)
from beatneat.providers.coverartarchive import CoverArtArchiveGateway
from beatneat.providers.credential_health import CREDENTIALS, CredentialWatch
from beatneat.providers.credentials import CredentialResolutionError, SecureCredentialResolver
from beatneat.providers.deezer import DeezerArtworkGateway
from beatneat.providers.discogs import (
    DiscogsLinkedArtworkGateway,
    DiscogsMasterArtworkGateway,
    DiscogsSingleArtworkGateway,
    DiscogsSingleSearchPolicy,
)
from beatneat.providers.discogs_release import DiscogsReleaseGateway, discogs_proof_images
from beatneat.providers.http import (
    CircuitBreakerPolicy,
    JsonHttpClient,
    LocalMirrorOrigin,
    ProviderCircuitBreaker,
    ProviderCircuitPersistence,
    ProviderRequestCoalescer,
    RateLimiter,
    RedirectPolicy,
    RedirectRule,
    RetryPolicy,
    set_research_share,
)
from beatneat.providers.itunes import ItunesArtworkGateway, ItunesOriginalAlbumGateway
from beatneat.providers.lastfm_top_tags import (
    LASTFM_MAX_REQUESTS_PER_SECOND,
    LastFmApiTransport,
    LastFmPause,
    LastFmTopTagsCache,
    LastFmTopTagsGateway,
)
from beatneat.providers.local_artwork import LocalArtworkGateway, LocalArtworkImageClient
from beatneat.providers.musicbrainz import (
    MusicBrainzGateway,
    musicbrainz_web_service_base,
)
from beatneat.providers.musicbrainz_artist_profile import MusicBrainzArtistProfileGateway
from beatneat.providers.musicbrainz_bands import MusicBrainzBandMembershipGateway
from beatneat.providers.musicbrainz_track_credits import MusicBrainzReleaseCreditsGateway
from beatneat.providers.musicbrainz_tracklists import MusicBrainzTracklistGateway
from beatneat.providers.musicbrainz_works import MusicBrainzWorkCreditsGateway
from beatneat.providers.original_album import (
    CombinedOriginalAlbumGateway,
    OriginalAlbumGateway,
)
from beatneat.providers.outgoing import LOOKUPS_OFF, Consent, GatedTransport, open_transport
from beatneat.providers.presence import ProviderPresence, ProviderSilence, deezer_refuses
from beatneat.providers.research_fields import ResearchFields
from beatneat.providers.reviewer_artwork import ReviewerImageFileClient
from beatneat.providers.wikidata import WikidataGateway

if TYPE_CHECKING:
    from beatneat.application.representative_artwork import RepresentativeArtworkService
    from beatneat.providers.lrclib import LrclibGateway


_ARTWORK_IMAGE_REQUESTS_PER_SECOND = 2.0
_ARTWORK_IMAGE_MEMORY_CACHE = ArtworkImageMemoryCache(maximum_bytes=48_000_000)
_LASTFM_TOP_TAGS_CACHE = LastFmTopTagsCache()
_LASTFM_PAUSE = LastFmPause()
_SHARED_LIMITERS: dict[tuple[str, float], RateLimiter] = {}
_SHARED_LIMITERS_LOCK = Lock()
_SHARED_CIRCUIT_BREAKERS: dict[tuple[str, int], ProviderCircuitBreaker] = {}
_SHARED_CIRCUIT_BREAKERS_LOCK = Lock()
_DEEZER_PRESENCE: dict[int, ProviderPresence] = {}
_DEEZER_PRESENCE_LOCK = Lock()
_SHARED_REQUEST_COALESCERS: dict[str, ProviderRequestCoalescer] = {}
_SHARED_REQUEST_COALESCERS_LOCK = Lock()
# 0.7.94 part B (A1): the shared breakers' threshold and longest cooldown follow
# breaker_failure_threshold and breaker_max_cooldown_seconds (configure_shared_providers); the
# 45 s base cooldown stays. Guarded by _SHARED_CIRCUIT_BREAKERS_LOCK.
_SHARED_BREAKER_POLICY = CircuitBreakerPolicy()
# 0.7.94 part B (A1): the shared breakers of the providers Deep Research asks, by their names
# (casefolded); the research completion pass waits until these are closed.
RESEARCH_PROVIDER_BREAKERS: frozenset[str] = frozenset(
    {"musicbrainz", "musicbrainz mirror", "wikidata", "apple itunes", "deezer", "discogs"}
)


# 0.7.69: the providers with a rate of their own and the most each allows. Until 0.7.69 the
# global provider_requests_per_second also capped them (the lower of the two).
MUSICBRAINZ_MAX_REQUESTS_PER_SECOND = 1.0
DEEZER_MAX_REQUESTS_PER_SECOND = 2.0
ITUNES_MAX_REQUESTS_PER_SECOND = 2.0
ACOUSTID_MAX_REQUESTS_PER_SECOND = 3.0


def discogs_single_search_policy(settings: UserSettings) -> DiscogsSingleSearchPolicy:
    """The Discogs single search's choices from Settings > Artwork (0.7.71)."""

    return DiscogsSingleSearchPolicy(
        requests=settings.artwork_discogs_single_requests,
        eps=settings.artwork_discogs_single_eps,
        offer_reissues=settings.artwork_discogs_single_offer_reissues,
        offer_undated=settings.artwork_discogs_single_offer_undated,
        year_window=settings.artwork_discogs_single_year_window,
        countries=discogs_country_names(settings.artwork_discogs_single_countries),
    )


def discogs_proof_policy(settings: UserSettings) -> DiscogsProofPolicy:
    """The Discogs release-proof settings (0.7.79, roadmap 23)."""

    return DiscogsProofPolicy(
        mode=settings.discogs_release_proof,
        last_year=settings.discogs_release_proof_last_year,
        shellac_any_year=settings.discogs_release_proof_78s_any_year,
        route=settings.discogs_release_proof_full_auto,
        requests=settings.discogs_release_proof_requests,
        duration_tolerance_seconds=settings.discogs_release_proof_length_tolerance_seconds,
        albums=settings.discogs_release_proof_albums,
        alternatives=settings.discogs_release_proof_alternatives,
        # 0.7.84 (ruling x): promotional pressings count only under any_official.
        promo_releases=settings.album_choice_promo_release == "any_official",
        # 0.7.84 (ruling z): Discogs compilations and budget-label LPs are no album.
        repackages_are_compilations=settings.album_choice_repackage_release == "compilation",
    )


def credit_model_policy(settings: UserSettings) -> CreditModelPolicy:
    """The performer/composer credit-model settings (0.7.79, roadmap 24)."""

    return CreditModelPolicy(
        mode=settings.credit_model_composer_artist,
        classical_artist=settings.credit_model_classical_artist,
        composer_field=settings.credit_model_composer_field,
        route=settings.credit_model_full_auto,
        work_lookups=settings.credit_model_work_lookups,
        duration_tolerance_seconds=settings.credit_model_length_tolerance_seconds,
        composer_names=composer_name_list(settings.credit_model_composer_names),
    )


def album_choice_policy(settings: UserSettings) -> AlbumChoicePolicy:
    """The album-choice rules' settings (0.7.73, docs/album-choice-rules.md)."""

    return AlbumChoicePolicy(
        single_later_album=settings.album_choice_single_later_album,
        much_later_album_years=settings.album_choice_much_later_album_years,
        va_original_later_album=settings.album_choice_va_original_later_album,
        bonus_track_album=settings.album_choice_bonus_track_album,
        late_edition_years=settings.album_choice_late_edition_years,
        duet_album=settings.album_choice_duet_album,
        hits_collection_debut=settings.album_choice_hits_collection_debut,
        hits_collection_album=settings.album_choice_hits_collection_album,
        b_side_before_soundtrack=settings.album_choice_b_side_before_soundtrack,
        lead_single_before_soundtrack=settings.album_choice_lead_single_before_soundtrack,
        artist_soundtrack=settings.album_choice_artist_soundtrack,
        composer_soundtrack_artist=settings.album_choice_composer_soundtrack_artist,
        archival_score=settings.album_choice_archival_score,
        archival_score_years=settings.album_choice_archival_score_years,
        several_name_soundtrack_artist=settings.album_choice_several_name_soundtrack_artist,
        mixed_credit_soundtrack=settings.album_choice_mixed_credit_soundtrack,
        edit_album=settings.album_choice_edit_album,
        single_only_automatic_last_year=settings.full_auto_single_only_automatic_last_year,
        # 0.7.77: rules j-o and the release rules b-e.
        single_before_hits_collection=settings.album_choice_single_before_hits_collection,
        collection_new_recording=settings.album_choice_collection_new_recording,
        film_composer_soundtrack_artist=settings.album_choice_film_composer_soundtrack_artist,
        artist_credited_compilation=settings.album_choice_artist_credited_compilation,
        single_title_clash=settings.album_choice_single_title_clash,
        ep_later_album=settings.album_choice_ep_later_album,
        flagged_release_rank=settings.album_choice_flagged_release_rank,
        other_act_recording=settings.album_choice_other_act_recording,
        # 0.7.79 (part A): the accuracy engine (roadmap items 20-22).
        earliest_release=settings.album_choice_earliest_release,
        earliest_release_lookups=settings.album_choice_earliest_release_lookups,
        earliest_release_lead=settings.album_choice_earliest_release_lead,
        negative_marker_routing=settings.album_choice_negative_marker_routing,
        version_identity=settings.album_choice_version_identity,
        version_tolerance_seconds=settings.album_choice_version_tolerance_seconds,
        fingerprint_identity=settings.album_choice_fingerprint_identity,
        # 0.7.84: rules (p)-(z).
        edition_only_release=settings.album_choice_edition_only_release,
        same_day_single_soundtrack=settings.album_choice_same_day_single_soundtrack,
        single_much_later_album=settings.album_choice_single_much_later_album,
        band_credit=settings.album_choice_band_credit,
        duet_without_primary_album=settings.album_choice_duet_without_primary_album,
        longer_take=settings.album_choice_longer_take,
        collection_remix=settings.album_choice_collection_remix,
        promo_release=settings.album_choice_promo_release,
        split_soundtrack=settings.album_choice_split_soundtrack,
        repackage_release=settings.album_choice_repackage_release,
        # 0.7.90 (part A): rules (aa)-(an).
        debut_best_of_album=settings.album_choice_debut_best_of_album,
        name_tag_artist_conflict=settings.album_choice_name_tag_artist_conflict,
        duet_credit_order=settings.album_choice_duet_credit_order,
        regional_title=settings.album_choice_regional_title,
        retitled_reissue=settings.album_choice_retitled_reissue,
        charity_ensemble=settings.album_choice_charity_ensemble,
        charity_ensemble_names=settings.album_choice_charity_ensemble_names,
        va_soundtrack_lead_act=settings.album_choice_va_soundtrack_lead_act,
        duet_credited_artist_album=settings.album_choice_duet_credited_artist_album,
        va_original_album_edition=settings.album_choice_va_original_album_edition,
        date_source_order=settings.album_choice_date_source_order,
        unordered_single_soundtrack=settings.album_choice_unordered_single_soundtrack,
        concept_album=settings.album_choice_concept_album,
        # 0.7.90 (part A): rules (ao)-(aw).
        same_day_duet_albums=settings.album_choice_same_day_duet_albums,
        solo_single_band_tag=settings.album_choice_solo_single_band_tag,
        uncontradicted_precise_date=settings.album_choice_uncontradicted_precise_date,
        library_fingerprint_identity=settings.album_choice_library_fingerprint_identity,
        regional_twin_title=settings.album_choice_regional_twin_title,
        # 0.7.91: rules (ay)-(bn) and their review fixes.
        unordered_single_hits_collection=settings.album_choice_unordered_single_hits_collection,
        later_main_edition_date=settings.album_choice_later_main_edition_date,
        machine_renamed_file_name=settings.album_choice_machine_renamed_file_name,
        instrumental_file_name=settings.album_choice_instrumental_file_name,
        credited_name=settings.album_choice_credited_name,
        showcase_group_album=settings.album_choice_showcase_group_album,
        debut_edition_country=settings.album_choice_debut_edition_country,
        new_mix_rerelease=settings.album_choice_new_mix_rerelease,
        va_library_copy_evidence=settings.album_choice_va_library_copy_evidence,
        unordered_single_compilation=settings.album_choice_unordered_single_compilation,
        debut_singles_collection=settings.album_choice_debut_singles_collection,
        album_before_single=settings.album_choice_album_before_single,
        reissue_only_catalog_date=settings.album_choice_reissue_only_catalog_date,
        library_fingerprint_holds=settings.album_choice_library_fingerprint_holds,
        track_position_edition=settings.album_choice_track_position_edition,
        album_title_source=settings.album_title_source,
        tag_year_original=settings.album_choice_tag_year_original,
        title_song_soundtrack=settings.album_choice_title_song_soundtrack,
        soundtrack_edit_single=settings.album_choice_soundtrack_edit_single,
        studio_cast_album=settings.album_choice_studio_cast_album,
        edit_b_side_parent=settings.album_choice_edit_b_side_parent,
        long_version=settings.album_choice_long_version,
        classical_va_copy=settings.album_choice_classical_va_copy,
        near_match_mix=settings.album_choice_near_match_mix,
        themes_collection=settings.album_choice_themes_collection,
        split_single_album_artist=settings.album_artist_split_single,
        hits_bonus_disc=settings.album_choice_hits_bonus_disc,
        soundtrack_rerecording=settings.album_choice_soundtrack_rerecording,
        duration_mismatch=settings.duration_mismatch_hold,
        # 0.7.94 part B: rules (bz)-(cf), A2, A7-A9.
        demo_album=settings.album_choice_demo_album,
        score_cue_soundtrack=settings.album_choice_score_cue_soundtrack,
        bbc_session_soundtrack=settings.album_choice_bbc_session_soundtrack,
        remix_album=settings.album_choice_remix_album,
        radio_edit_collection=settings.album_choice_radio_edit_collection,
        foreign_edition_album=settings.album_choice_foreign_edition_album,
        bonus_disc_b_side=settings.album_choice_bonus_disc_b_side,
        twin_decision_lead=settings.album_choice_twin_decision_lead,
        twin_precise_date=settings.album_choice_twin_precise_date,
        joint_track_credit=settings.album_artist_joint_track_credit,
        track_position_ambiguous=settings.album_choice_track_position_ambiguous,
        identity_fingerprint_conflict=settings.identity_fingerprint_conflict,
        fingerprint_alignment_seconds=settings.fingerprint_alignment_max_seconds,
        # 0.7.96 part B: short clips by containment.
        short_clip_containment=settings.fingerprint_short_clip_containment == "contain",
        # 0.7.95: ruling ch and the rule-conflict evidence.
        edition_recording=settings.album_choice_edition_recording,
        radio_edit_recording=settings.album_choice_radio_edit_recording,
        joint_album=settings.album_artist_joint_album,
        rule_conflict_evidence=settings.rule_conflict_evidence,
        # 0.7.96 part A: rules (cv)-(dg).
        length_fingerprint_identity=settings.album_choice_length_fingerprint_identity,
        long_version_lp=settings.album_choice_long_version_lp,
        near_match_remix_title=settings.album_choice_near_match_remix_title,
        independent_debut=settings.album_choice_independent_debut,
        reissue_soundtrack_song=settings.album_choice_reissue_soundtrack_song,
        remaster_outtake_date=settings.album_choice_remaster_outtake_date,
        album_title_original_edition=settings.album_title_original_edition,
        implausible_musicbrainz_date=settings.album_choice_implausible_musicbrainz_date,
        same_month_composer_soundtrack=settings.album_choice_same_month_composer_soundtrack,
        # 0.7.97 part A: recording-identity signals and premiere dates.
        window_compare=settings.fingerprint_window_compare == "on",
        stereo_rerecording_signal=settings.stereo_rerecording_signal,
        stereo_era_first_year=settings.stereo_era_first_year,
        film_premiere_dates=settings.album_date_film_premiere,
        # 0.8.x (unreleased): a fingerprint-confirmed edit takes its parent album.
        fingerprint_edit=settings.album_choice_fingerprint_edit,
        ffmpeg_executable=settings.ffmpeg_executable,
        # 0.7.79 part B: the Discogs release proof's and the credit model's research settings.
        evidence_stamp=discogs_proof_policy(settings).research_stamp()
        + credit_model_policy(settings).research_stamp(),
    )


def musicbrainz_rate(settings: UserSettings) -> float:
    """MusicBrainz's rate (``musicbrainz_requests_per_second``; its documented limit is 1/s)."""

    return min(settings.musicbrainz_requests_per_second, MUSICBRAINZ_MAX_REQUESTS_PER_SECOND)


@dataclass(frozen=True, slots=True)
class MusicBrainzWebService:
    """Where MusicBrainz web-service requests go (0.7.78): musicbrainz.org, or a mirror."""

    base_url: str
    requests_per_second: float
    mirror: LocalMirrorOrigin | None
    # The shared limiter, breaker and coalescer: a mirror's never throttle musicbrainz.org's.
    name: str


def musicbrainz_web_service(settings: UserSettings) -> MusicBrainzWebService:
    """musicbrainz.org at ``musicbrainz_requests_per_second`` (at most 1/s), or the configured
    ``musicbrainz_mirror_url`` at ``musicbrainz_mirror_requests_per_second``."""

    if settings.musicbrainz_mirror_url:
        return MusicBrainzWebService(
            base_url=musicbrainz_web_service_base(settings.musicbrainz_mirror_url),
            requests_per_second=settings.musicbrainz_mirror_requests_per_second,
            mirror=LocalMirrorOrigin.from_url(settings.musicbrainz_mirror_url),
            name="MusicBrainz mirror",
        )
    return MusicBrainzWebService(
        base_url=musicbrainz_web_service_base(None),
        requests_per_second=musicbrainz_rate(settings),
        mirror=None,
        name="MusicBrainz",
    )


def _open(
    service: str, session_factory: SessionFactory, settings: UserSettings, **options: Any
) -> GatedTransport:
    """The way out to ``service`` (0.9.10, ``providers/outgoing``): each request asks the saved
    settings first. ``settings`` answer while nothing is saved."""

    return open_transport(service, saved_consent(session_factory, settings), **options)


def _web_service_client(
    service: MusicBrainzWebService,
    settings: UserSettings,
    session_factory: SessionFactory,
    retry_policy: RetryPolicy | None,
    *,
    outgoing: str = "musicbrainz",
) -> JsonHttpClient:
    return JsonHttpClient(
        transport=_open(outgoing, session_factory, settings, mirror=service.mirror),
        rate_limiter=_shared_rate_limiter(service.name.casefold(), service.requests_per_second),
        circuit_breaker=_shared_circuit_breaker(service.name, session_factory),
        request_coalescer=_shared_request_coalescer(service.name),
        retry_policy=retry_policy,
        mirror=service.mirror,
        # 0.7.94 (part B, A1): an HTTP 503 slows the shared limiter down before it counts
        # toward the breaker (musicbrainz.org or the mirror alike).
        slow_down_on_service_unavailable=settings.musicbrainz_503_backoff == "slow_down",
        # 0.8.x (unreleased): a mirror's busy answer (503/504: a cold Solr search ran out of
        # time) is asked again with backoff before it counts toward the cooldown.
        busy_retries=(
            int(settings.musicbrainz_mirror_busy_retries) if service.mirror is not None else 0
        ),
    )


def public_musicbrainz_web_service(settings: UserSettings) -> MusicBrainzWebService:
    """musicbrainz.org at its own rate (at most 1/s), whatever the mirror setting says."""

    return MusicBrainzWebService(
        base_url=musicbrainz_web_service_base(None),
        requests_per_second=musicbrainz_rate(settings),
        mirror=None,
        name="MusicBrainz",
    )


def musicbrainz_mirror_client(
    settings: UserSettings,
    session_factory: SessionFactory,
    *,
    retry_policy: RetryPolicy | None = None,
) -> JsonHttpClient | None:
    """0.7.99: the mirror's own client, without the fallback (the health probe's);
    None without ``musicbrainz_mirror_url``."""

    if not settings.musicbrainz_mirror_url:
        return None
    configure_shared_providers(settings)
    return _web_service_client(
        musicbrainz_web_service(settings),
        settings,
        session_factory,
        retry_policy,
        outgoing="mirror_health",
    )


def musicbrainz_http_client(
    settings: UserSettings,
    session_factory: SessionFactory,
    *,
    retry_policy: RetryPolicy | None = None,
) -> JsonHttpClient:
    """The MusicBrainz client every gateway shares: one limiter, breaker and coalescer per
    destination (0.7.78: musicbrainz.org or the mirror).

    0.7.99: with a mirror, its client stands behind
    ``providers/musicbrainz_mirror.MirrorFallbackClient``: when the mirror does not answer, a
    request goes to musicbrainz.org through the public service's own client (its shared 1/s
    limiter, breaker and coalescer) under ``musicbrainz_mirror_fallback`` =
    ``public_rate_limited`` (default), waits for the mirror (``wait``) or fails (``fail``); every
    outcome feeds ``application/musicbrainz_mirror_health`` (``system.status``)."""

    from beatneat.application.musicbrainz_mirror_health import TRACKER
    from beatneat.providers.musicbrainz_mirror import (
        MirrorFallbackClient,
        MirrorFallbackPolicy,
    )

    service = musicbrainz_web_service(settings)
    # 0.7.90 (part B): the share of every shared limiter batch research gets beside others;
    # 0.7.94 (part B): and the shared breakers' threshold and longest cooldown.
    configure_shared_providers(settings)
    client = _web_service_client(service, settings, session_factory, retry_policy)
    if service.mirror is None:
        return client
    breaker = _shared_circuit_breaker(service.name, session_factory)

    def public() -> JsonHttpClient:
        return _web_service_client(
            public_musicbrainz_web_service(settings), settings, session_factory, retry_policy
        )

    return MirrorFallbackClient(
        mirror=client,
        mirror_base=service.base_url,
        public=public,
        policy=MirrorFallbackPolicy(
            mode=settings.musicbrainz_mirror_fallback,
            wait_seconds=float(settings.musicbrainz_mirror_wait_seconds),
        ),
        observer=TRACKER,
        cooldown_remaining=lambda: _cooldown_remaining(breaker),
        user_agent=f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)",
    )


def musicbrainz_mirror_breaker_snapshot(
    settings: UserSettings, session_factory: SessionFactory
) -> dict[str, object] | None:
    """0.7.99: the mirror's shared breaker (state, cooldown), None without one."""

    if not settings.musicbrainz_mirror_url:
        return None
    return _shared_circuit_breaker(
        musicbrainz_web_service(settings).name, session_factory
    ).snapshot()


def shared_breaker_policy(settings: UserSettings) -> CircuitBreakerPolicy:
    """The shared breakers' policy from ``breaker_failure_threshold`` and
    ``breaker_max_cooldown_seconds`` (0.7.94 part B, A1; the 45 s base cooldown stays)."""

    return CircuitBreakerPolicy(
        failure_threshold=int(settings.breaker_failure_threshold),
        maximum_cooldown_seconds=float(settings.breaker_max_cooldown_seconds),
    )


# 0.7.99: while lookups fall back to musicbrainz.org (a mirror configured,
# musicbrainz_mirror_fallback = public_rate_limited), the mirror's open breaker does not hold up
# the research completion pass. Set by configure_shared_providers.
_MIRROR_FALLS_BACK = False
# 0.9.10: Ask Deezer (deezer_enabled).
_DEEZER_ASKED = True


def configure_shared_providers(settings: UserSettings) -> None:
    """Bring the process-wide provider state in line with the settings.

    0.7.90 (part B): the research share of every shared limiter. 0.7.94 (part B, A1): the
    threshold and longest cooldown of every shared circuit breaker, those already built
    included (they live as long as the process). Called whenever a provider client is built
    with the current settings and whenever the automation service loads them.
    """

    global _SHARED_BREAKER_POLICY, _MIRROR_FALLS_BACK, _DEEZER_ASKED
    _DEEZER_ASKED = bool(getattr(settings, "deezer_enabled", True))
    set_research_share(settings.provider_rate_research_share / 100)
    _MIRROR_FALLS_BACK = bool(
        getattr(settings, "musicbrainz_mirror_url", None)
        and getattr(settings, "musicbrainz_mirror_fallback", "fail") == "public_rate_limited"
    )
    policy = shared_breaker_policy(settings)
    with _SHARED_CIRCUIT_BREAKERS_LOCK:
        if policy == _SHARED_BREAKER_POLICY:
            return
        _SHARED_BREAKER_POLICY = policy
        breakers = tuple(_SHARED_CIRCUIT_BREAKERS.values())
    for breaker in breakers:
        breaker.set_policy(policy)


def deezer_rate(settings: UserSettings) -> float:
    return min(settings.deezer_requests_per_second, DEEZER_MAX_REQUESTS_PER_SECOND)


def itunes_rate(settings: UserSettings) -> float:
    return min(settings.itunes_requests_per_second, ITUNES_MAX_REQUESTS_PER_SECOND)


def acoustid_rate(settings: UserSettings) -> float:
    return min(settings.acoustid_requests_per_second, ACOUSTID_MAX_REQUESTS_PER_SECOND)


def musicbrainz_fixed_id_cache_days(settings: UserSettings) -> int | None:
    """How long a MusicBrainz lookup by a fixed id stays cached (0.7.69); ``None`` when the
    cache never expires (``cache_ttl_days`` unlimited)."""

    if settings.cache_ttl_days is None:
        return None
    return settings.musicbrainz_fixed_id_cache_days


# 0.7.96 part C (N3): the Deep Research lanes against musicbrainz.org; more lanes
# only queue on its one request per second (each track's research budget runs out waiting).
PUBLIC_MUSICBRAINZ_DEEP_RESEARCH_LANES = 6


def deep_research_lanes(settings: UserSettings) -> int:
    """How many tracks Deep Research works on at once (0.7.96 part C, N3): the setting
    ``processing_lanes_deep_research``, but at most 6 unless a MusicBrainz mirror
    (``musicbrainz_mirror_url``) answers the lookups."""

    # A stand-in settings object without the fields takes the default (six lanes).
    lanes = int(
        getattr(settings, "processing_lanes_deep_research", PUBLIC_MUSICBRAINZ_DEEP_RESEARCH_LANES)
    )
    if not str(getattr(settings, "musicbrainz_mirror_url", None) or "").strip():
        lanes = min(lanes, PUBLIC_MUSICBRAINZ_DEEP_RESEARCH_LANES)
    return max(1, lanes)


def shared_limiter_statistics() -> list[dict[str, object]]:
    """Each shared provider limiter's requests and waits by caller (0.7.90 part B): batch
    research, discovery, interactive requests and the rest, for ``system.activity``."""

    with _SHARED_LIMITERS_LOCK:
        limiters = sorted(_SHARED_LIMITERS.items())
    return [
        {"provider": provider, **limiter.statistics()} for (provider, _rate), limiter in limiters
    ]


def _apple_song_limiter(settings: UserSettings, longest: float) -> RateLimiter:
    """0.9.10: song searches at ``longest`` a second at most, within Apple's one pace, which the
    cover and album searches share."""

    whole = _shared_rate_limiter("itunes", itunes_rate(settings))
    if whole.requests_per_second <= longest:
        return whole
    key = ("itunes-songs", longest)
    with _SHARED_LIMITERS_LOCK:
        limiter = _SHARED_LIMITERS.get(key)
        if limiter is None or limiter.within is not whole:  # Apple's pace was changed
            limiter = RateLimiter(requests_per_second=longest, within=whole)
            _SHARED_LIMITERS[key] = limiter
        return limiter


def _shared_rate_limiter(provider: str, requests_per_second: float) -> RateLimiter:
    """Share one process-wide provider quota across parallel track workers."""

    key = (provider, float(requests_per_second))
    with _SHARED_LIMITERS_LOCK:
        limiter = _SHARED_LIMITERS.get(key)
        if limiter is None:
            limiter = RateLimiter(requests_per_second=requests_per_second)
            _SHARED_LIMITERS[key] = limiter
        return limiter


class _PersistentProviderCooldown(ProviderCircuitPersistence):
    """Store only a provider outage expiry; no query, response, or credential data."""

    def __init__(self, session_factory: SessionFactory, provider: str) -> None:
        self._cache = TransactionalProviderCache(session_factory)
        self._key = "cooldown-v1:" + " ".join(provider.split()).casefold()

    def load_cooldown_seconds(self) -> float:
        now = _utc_now()
        try:
            record = self._cache.get(provider="provider-outage", key=self._key, now=now)
        except (SQLAlchemyError, OSError, ValueError):
            return 0.0
        if record is None or record.expires_at is None or record.payload.get("state") != "open":
            return 0.0
        return max(0.0, (record.expires_at - now).total_seconds())

    def record_open(self, cooldown_seconds: float) -> None:
        now = _utc_now()
        try:
            self._cache.upsert(
                provider="provider-outage",
                key=self._key,
                payload={"state": "open"},
                retrieved_at=now,
                expires_at=now + timedelta(seconds=cooldown_seconds),
            )
        except (SQLAlchemyError, OSError, ValueError):
            # Provider availability must never depend on optional cooldown telemetry.
            return

    def record_closed(self) -> None:
        now = _utc_now()
        try:
            self._cache.upsert(
                provider="provider-outage",
                key=self._key,
                payload={"state": "closed"},
                retrieved_at=now,
                expires_at=now,
            )
        except (SQLAlchemyError, OSError, ValueError):
            return


def _credential_watch(
    provider: str, secret: str | None, session_factory: SessionFactory
) -> CredentialWatch | None:
    """A keyed provider client's watch on its key (0.8.x unreleased; None without a key): a
    refused key pauses the provider and shows in ``system.status``'s ``provider_credentials``."""

    if not secret:
        return None
    return CredentialWatch(
        provider=provider, secret=secret, cache=TransactionalProviderCache(session_factory)
    )


def _shared_circuit_breaker(
    provider: str, session_factory: SessionFactory
) -> ProviderCircuitBreaker:
    """Share one process-wide and restart-safe provider outage cooldown."""

    key = (" ".join(provider.split()).casefold(), id(session_factory))
    with _SHARED_CIRCUIT_BREAKERS_LOCK:
        breaker = _SHARED_CIRCUIT_BREAKERS.get(key)
        if breaker is None:
            breaker = ProviderCircuitBreaker(
                provider,
                policy=_SHARED_BREAKER_POLICY,
                persistence=_PersistentProviderCooldown(session_factory, provider),
            )
            _SHARED_CIRCUIT_BREAKERS[key] = breaker
        return breaker


def _other_service_reached(session_factory: SessionFactory) -> bool:
    # No extra requests. Only trust a recent answer in this library.
    with _SHARED_CIRCUIT_BREAKERS_LOCK:
        others = tuple(
            breaker
            for (name, factory), breaker in _SHARED_CIRCUIT_BREAKERS.items()
            if factory == id(session_factory) and name != "deezer"
        )
    return any(breaker.answered_recently(60) for breaker in others)


def _deezer_presence(session_factory: SessionFactory) -> ProviderPresence:
    """The process's one view of whether Deezer still answers (``providers.presence``)."""

    with _DEEZER_PRESENCE_LOCK:
        presence = _DEEZER_PRESENCE.get(id(session_factory))
        if presence is None:
            presence = ProviderPresence(
                "Deezer",
                cache=TransactionalProviderCache(session_factory),
                refuses=deezer_refuses,
                other_service_reached=partial(_other_service_reached, session_factory),
            )
            _DEEZER_PRESENCE[id(session_factory)] = presence
        return presence


def deezer_silence(session_factory: SessionFactory) -> ProviderSilence | None:
    """Since when Deezer has answered nothing, or None while it counts as reachable."""

    return _deezer_presence(session_factory).silence(now=_utc_now())


def deezer_http_client(
    session_factory: SessionFactory, settings: UserSettings, *, now: Callable[[], datetime]
) -> JsonHttpClient:
    """The client of everything that asks Deezer: one rate, one breaker and one presence."""

    return JsonHttpClient(
        transport=_open("deezer", session_factory, settings),
        rate_limiter=_shared_rate_limiter("deezer", deezer_rate(settings)),
        circuit_breaker=_shared_circuit_breaker("Deezer", session_factory),
        request_coalescer=_shared_request_coalescer("Deezer"),
        retry_policy=RetryPolicy(max_attempts=1),
        ask_through=partial(_deezer_presence(session_factory).ask, now=now),
    )


def deezer_image_transport(
    session_factory: SessionFactory, settings: UserSettings
) -> GatedTransport:
    """How Deezer's pictures are fetched: not at all while Ask Deezer is off. One already in
    memory still shows."""

    return _open(
        "deezer",
        session_factory,
        settings,
        maximum_body_bytes=25_000_000,
        redirect_policy=DEEZER_IMAGE_POLICY,
    )


def _cooldown_remaining(breaker: ProviderCircuitBreaker) -> float:
    """Seconds left in a shared provider cooldown (0 when the circuit is closed)."""

    value = breaker.snapshot().get("cooldown_remaining_seconds", 0.0)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _research_provider_breakers() -> list[ProviderCircuitBreaker]:
    with _SHARED_CIRCUIT_BREAKERS_LOCK:
        found = [
            (name, factory, breaker)
            for (name, factory), breaker in _SHARED_CIRCUIT_BREAKERS.items()
            if name in RESEARCH_PROVIDER_BREAKERS
            # 0.7.99: musicbrainz.org answers for the mirror meanwhile.
            and not (_MIRROR_FALLS_BACK and name == "musicbrainz mirror")
        ]
    return [
        breaker
        for name, factory, breaker in found
        if name != "deezer" or _research_waits_for_deezer(factory)
    ]


def _research_waits_for_deezer(factory: int) -> bool:
    """0.9.10: nothing waits for Deezer while it is off or has stopped answering."""

    presence = _DEEZER_PRESENCE.get(factory)
    return _DEEZER_ASKED and (presence is None or presence.silence(now=_utc_now()) is None)


def research_provider_cooldown_remaining() -> float:
    """Seconds until every shared breaker of the providers Deep Research asks is closed
    (0.7.94 part B, A1: the research completion pass waits for it); 0 when all are closed."""

    return max(
        (_cooldown_remaining(breaker) for breaker in _research_provider_breakers()), default=0.0
    )


def open_research_provider_breakers() -> list[str]:
    """The providers Deep Research asks whose shared breaker is open now (0.7.94 part B)."""

    return sorted(
        {
            str(breaker.snapshot()["provider"])
            for breaker in _research_provider_breakers()
            if _cooldown_remaining(breaker) > 0
        }
    )


def shared_provider_circuit_status() -> list[dict[str, object]]:
    """Return deterministic, sanitized process-local provider outage evidence."""

    with _SHARED_CIRCUIT_BREAKERS_LOCK:
        breakers = tuple(_SHARED_CIRCUIT_BREAKERS.values())
    return sorted(
        (breaker.snapshot() for breaker in breakers),
        key=lambda item: str(item["provider"]).casefold(),
    )


def _shared_request_coalescer(provider: str) -> ProviderRequestCoalescer:
    """Share one exact-request single-flight boundary across provider workers."""

    key = " ".join(provider.split()).casefold()
    with _SHARED_REQUEST_COALESCERS_LOCK:
        coalescer = _SHARED_REQUEST_COALESCERS.get(key)
        if coalescer is None:
            coalescer = ProviderRequestCoalescer(provider)
            _SHARED_REQUEST_COALESCERS[key] = coalescer
        return coalescer


def shared_provider_query_coalescing_status() -> list[dict[str, object]]:
    """Return deterministic, sanitized process-local single-flight evidence."""

    with _SHARED_REQUEST_COALESCERS_LOCK:
        coalescers = tuple(_SHARED_REQUEST_COALESCERS.values())
    return sorted(
        (coalescer.snapshot() for coalescer in coalescers),
        key=lambda item: str(item["provider"]).casefold(),
    )


class TransactionalProviderCache:
    """Use one short transaction per cache operation to avoid cross-session SQLite locks."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def get(
        self, *, provider: str, key: str, now: datetime | None = None
    ) -> ProviderCacheRecord | None:
        with self._session_factory() as session:
            return ProviderCacheRepository(session).get(provider=provider, key=key, now=now)

    def upsert(
        self,
        *,
        provider: str,
        key: str,
        payload: Mapping[str, object],
        retrieved_at: datetime | None = None,
        expires_at: datetime | None = None,
    ) -> ProviderCacheRecord:
        with self._session_factory.begin() as session:
            return ProviderCacheRepository(session).upsert(
                provider=provider,
                key=key,
                payload=payload,
                retrieved_at=retrieved_at,
                expires_at=expires_at,
            )


class FreshProviderCache:
    """0.8.61: a cache that answers nothing from what it holds and keeps what it is given.

    Check matched tracks against MusicBrainz needs MusicBrainz's answer of today, never the
    answer research cached weeks ago; what it reads still refreshes the shared cache, so later
    research starts from the current data too.
    """

    def __init__(self, inner: TransactionalProviderCache) -> None:
        self._inner = inner

    def get(
        self, *, provider: str, key: str, now: datetime | None = None
    ) -> ProviderCacheRecord | None:
        del provider, key, now
        return None

    def upsert(
        self,
        *,
        provider: str,
        key: str,
        payload: Mapping[str, object],
        retrieved_at: datetime | None = None,
        expires_at: datetime | None = None,
    ) -> ProviderCacheRecord:
        return self._inner.upsert(
            provider=provider,
            key=key,
            payload=payload,
            retrieved_at=retrieved_at,
            expires_at=expires_at,
        )


MUSICBRAINZ_LOOKUPS_OFF = (
    "Turn on online lookups and MusicBrainz in Settings > Identification and research > Online "
    "sources first."
)


def create_musicbrainz_recheck_gateway(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    now: Callable[[], datetime] | None = None,
) -> MusicBrainzGateway:
    """0.8.61: the MusicBrainz gateway of Check matched tracks against MusicBrainz.

    It is research's own client (``musicbrainz_http_client``): the configured mirror at its own
    rate when ``musicbrainz_mirror_url`` is set (with ``musicbrainz_mirror_fallback``), else
    musicbrainz.org at ``musicbrainz_requests_per_second``, at most one request per second, on
    the limiter, breaker and coalescer every MusicBrainz lookup shares. Its cache never answers
    (``FreshProviderCache``): every recording is read as MusicBrainz has it now.
    """

    if not settings.online_lookup_enabled or not settings.musicbrainz_enabled:
        raise ValueError(MUSICBRAINZ_LOOKUPS_OFF)
    return MusicBrainzGateway(
        http_client=musicbrainz_http_client(settings, session_factory),
        cache=FreshProviderCache(TransactionalProviderCache(session_factory)),
        now=_utc_now if now is None else now,
        cache_days=settings.cache_ttl_days,
        fixed_id_cache_days=musicbrainz_fixed_id_cache_days(settings),
        base_url=musicbrainz_web_service(settings).base_url,
        browse_time_limit_seconds=float(settings.musicbrainz_browse_time_limit_seconds),
    )


def create_lrclib_gateway(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    now: Callable[[], datetime] | None = None,
) -> LrclibGateway:
    """Use the same LRCLIB cooldown, cache and request limit for both lyrics workflows."""

    from beatneat.providers.lrclib import LrclibCooldownTransport, LrclibGateway

    cache = TransactionalProviderCache(session_factory)
    timestamp = now or _utc_now
    configure_shared_providers(settings)
    return LrclibGateway(
        http_client=JsonHttpClient(
            transport=LrclibCooldownTransport(
                _open("lrclib", session_factory, settings), cache=cache, now=timestamp
            ),
            rate_limiter=_shared_rate_limiter("lrclib", 0.75),
            circuit_breaker=_shared_circuit_breaker("LRCLIB", session_factory),
            request_coalescer=_shared_request_coalescer("LRCLIB"),
            retry_policy=RetryPolicy(max_attempts=1),
        ),
        now=timestamp,
        cache=cache,
        cache_days=settings.cache_ttl_days,
    )


def create_discogs_release_gateway(
    session_factory: SessionFactory, settings: UserSettings, *, service: str = "discogs"
) -> DiscogsReleaseGateway:
    """One Discogs release or master per request, cached for a year, through Discogs' limiter
    (0.7.96 part A: the edition check of a cover pinned to a self-titled album). The stored
    token is used when there is one; Discogs answers release lookups without one too.
    0.9.10: with online lookups off only the cache answers, and the token isn't even read."""

    discogs_token = _discogs_token(settings) if settings.online_lookup_enabled else None
    return DiscogsReleaseGateway(
        token=discogs_token,
        http_client=JsonHttpClient(
            transport=_open(service, session_factory, settings),
            rate_limiter=_shared_rate_limiter(
                "discogs", min(settings.provider_requests_per_second, 1.0)
            ),
            circuit_breaker=_shared_circuit_breaker("Discogs", session_factory),
            request_coalescer=_shared_request_coalescer("Discogs"),
            credential_watch=_credential_watch("discogs", discogs_token, session_factory),
            retry_policy=RetryPolicy(max_attempts=1),
        ),
        cache=TransactionalProviderCache(session_factory),
        now=_utc_now,
    )


def create_cover_art_archive_gateway(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    now: Callable[[], datetime] | None = None,
) -> CoverArtArchiveGateway:
    """Build an explicit metadata-only CAA gateway with transactional caching."""

    if not settings.online_lookup_enabled:
        raise ValueError(LOOKUPS_OFF)
    configure_shared_providers(settings)  # 0.7.94 part B: the breakers' settings
    timestamp = _utc_now if now is None else now
    redirect_policy = RedirectPolicy(
        allowed_hosts=frozenset(),
        rules=(
            RedirectRule(
                hosts=frozenset({"coverartarchive.org"}),
                path_prefixes=("/release/", "/release-group/"),
            ),
            RedirectRule(
                hosts=frozenset({"archive.org"}),
                path_prefixes=("/download/mbid-",),
            ),
            RedirectRule(
                host_suffixes=(".archive.org",),
                path_prefixes=("/download/mbid-",),
                path_fragments=("/items/mbid-",),
            ),
        ),
        maximum_redirects=2,
    )
    return CoverArtArchiveGateway(
        http_client=JsonHttpClient(
            transport=_open(
                "coverartarchive", session_factory, settings, redirect_policy=redirect_policy
            ),
            rate_limiter=_shared_rate_limiter(
                "coverartarchive", min(settings.provider_requests_per_second, 1.0)
            ),
            circuit_breaker=_shared_circuit_breaker("Cover Art Archive", session_factory),
            request_coalescer=_shared_request_coalescer("Cover Art Archive"),
            response_url_policy=redirect_policy,
            retry_policy=RetryPolicy(max_attempts=1),
        ),
        cache=TransactionalProviderCache(session_factory),
        now=timestamp,
        cache_days=settings.cache_ttl_days,
    )


def _lastfm_client(
    settings: UserSettings, session_factory: SessionFactory, service: str = "lastfm"
) -> JsonHttpClient:
    return JsonHttpClient(
        transport=LastFmApiTransport(
            _open(service, session_factory, settings), now=_utc_now, pause=_LASTFM_PAUSE
        ),
        rate_limiter=_shared_rate_limiter(
            "Last.fm", min(settings.provider_requests_per_second, LASTFM_MAX_REQUESTS_PER_SECOND)
        ),
        circuit_breaker=_shared_circuit_breaker("Last.fm", session_factory),
        request_coalescer=_shared_request_coalescer("Last.fm"),
        retry_policy=RetryPolicy(max_attempts=1),
    )


def create_lastfm_top_tags_gateway(
    settings: UserSettings, session_factory: SessionFactory
) -> LastFmTopTagsGateway:
    """Use the local Last.fm credential and share the artwork request budget."""
    if not settings.lastfm_credential_ref:
        raise ValueError("Add a Last.fm API key in Settings before looking up genres.")
    return LastFmTopTagsGateway(
        http_client=_lastfm_client(settings, session_factory, "lastfm_tags"),
        credentials=SecureCredentialResolver(),
        credential_reference=settings.lastfm_credential_ref,
        cache=_LASTFM_TOP_TAGS_CACHE,
        now=_utc_now,
    )


def create_artwork_discovery_service(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    now: Callable[[], datetime] | None = None,
) -> ArtworkDiscoveryService:
    """Build bounded exact-release and public-catalog artwork discovery.

    0.7.71 (part D): with MusicBrainz (``musicbrainz_enabled``) off, discovery sends nothing to
    MusicBrainz: no album-group gateway (other editions of the album group, the album search,
    a reviewer album's editions), no linked Discogs releases (found through a MusicBrainz
    release's links) and no Fanart.tv (which reads the release group's artist from MusicBrainz).
    The Cover Art Archive, Apple, Deezer, the Discogs catalog searches and the other sources are
    asked as before.
    """

    gateway = create_cover_art_archive_gateway(session_factory, settings, now=now)
    timestamp = _utc_now if now is None else now
    itunes = ItunesArtworkGateway(
        http_client=JsonHttpClient(
            transport=_open("itunes", session_factory, settings),
            rate_limiter=_shared_rate_limiter("itunes", itunes_rate(settings)),
            circuit_breaker=_shared_circuit_breaker("Apple iTunes", session_factory),
            request_coalescer=_shared_request_coalescer("Apple iTunes"),
            retry_policy=RetryPolicy(max_attempts=1),
        ),
        cache=TransactionalProviderCache(session_factory),
        now=timestamp,
        cache_days=settings.cache_ttl_days,
        storefront_country=settings.artwork_storefront_country,
    )
    store_catalogs: list[ArtworkCatalogGateway] = [itunes]
    if settings.deezer_enabled:
        store_catalogs.append(
            DeezerArtworkGateway(
                http_client=deezer_http_client(session_factory, settings, now=timestamp),
                cache=TransactionalProviderCache(session_factory),
                now=timestamp,
                cache_days=settings.cache_ttl_days,
            )
        )
    musicbrainz = (
        MusicBrainzGateway(
            http_client=musicbrainz_http_client(
                settings, session_factory, retry_policy=RetryPolicy(max_attempts=1)
            ),
            cache=TransactionalProviderCache(session_factory),
            now=timestamp,
            cache_days=settings.cache_ttl_days,
            fixed_id_cache_days=musicbrainz_fixed_id_cache_days(settings),
            base_url=musicbrainz_web_service(settings).base_url,
            browse_time_limit_seconds=float(settings.musicbrainz_browse_time_limit_seconds),
        )
        if settings.musicbrainz_enabled
        else None
    )
    discogs_artwork_token = _discogs_token(settings)
    linked_releases: tuple[DiscogsLinkedArtworkGateway, ...] = (
        (
            DiscogsLinkedArtworkGateway(
                http_client=JsonHttpClient(
                    transport=_open("discogs", session_factory, settings),
                    # Discogs allows 60 authenticated or 25 anonymous requests per minute (0.7.11).
                    rate_limiter=_shared_rate_limiter(
                        "discogs",
                        min(
                            settings.provider_requests_per_second,
                            1.0 if discogs_artwork_token else 0.4,
                        ),
                    ),
                    circuit_breaker=_shared_circuit_breaker("Discogs", session_factory),
                    request_coalescer=_shared_request_coalescer("Discogs"),
                    credential_watch=_credential_watch(
                        "discogs", discogs_artwork_token, session_factory
                    ),
                    retry_policy=RetryPolicy(max_attempts=1),
                ),
                cache=TransactionalProviderCache(session_factory),
                now=timestamp,
                cache_days=settings.cache_ttl_days,
                token=discogs_artwork_token,
                musicbrainz_http_client=musicbrainz_http_client(
                    settings, session_factory, retry_policy=RetryPolicy(max_attempts=1)
                ),
                musicbrainz_base=musicbrainz_web_service(settings).base_url,
            ),
        )
        if settings.musicbrainz_enabled
        else ()
    )
    # 0.7.30: a reviewer-supplied album without a Cover Art Archive front of its original
    # edition is searched among Discogs album masters (database search needs the token).
    album_masters: tuple[DiscogsMasterArtworkGateway, ...] = (
        (
            DiscogsMasterArtworkGateway(
                http_client=JsonHttpClient(
                    transport=_open("discogs_search", session_factory, settings),
                    rate_limiter=_shared_rate_limiter(
                        "discogs", min(settings.provider_requests_per_second, 1.0)
                    ),
                    circuit_breaker=_shared_circuit_breaker("Discogs", session_factory),
                    request_coalescer=_shared_request_coalescer("Discogs"),
                    credential_watch=_credential_watch(
                        "discogs", discogs_artwork_token, session_factory
                    ),
                    retry_policy=RetryPolicy(max_attempts=1),
                ),
                cache=TransactionalProviderCache(session_factory),
                now=timestamp,
                token=discogs_artwork_token,
                cache_days=settings.cache_ttl_days,
            ),
        )
        if settings.discogs_search_enabled and discogs_artwork_token
        else ()
    )
    # 0.7.70 (roadmap 13, setting artwork_discogs_single_search): a single's or an EP's own
    # 7-inch, 10-inch, 45 and 78 rpm releases (database search needs the token too).
    single_releases: tuple[DiscogsSingleArtworkGateway, ...] = (
        (
            DiscogsSingleArtworkGateway(
                http_client=JsonHttpClient(
                    transport=_open("discogs_search", session_factory, settings),
                    rate_limiter=_shared_rate_limiter(
                        "discogs", min(settings.provider_requests_per_second, 1.0)
                    ),
                    circuit_breaker=_shared_circuit_breaker("Discogs", session_factory),
                    request_coalescer=_shared_request_coalescer("Discogs"),
                    credential_watch=_credential_watch(
                        "discogs", discogs_artwork_token, session_factory
                    ),
                    retry_policy=RetryPolicy(max_attempts=1),
                ),
                cache=TransactionalProviderCache(session_factory),
                now=timestamp,
                token=discogs_artwork_token,
                cache_days=settings.cache_ttl_days,
                policy=discogs_single_search_policy(settings),
            ),
        )
        if settings.artwork_discogs_single_search
        and settings.discogs_search_enabled
        and discogs_artwork_token
        else ()
    )
    cover_art_image_client = ArtworkImageClient(
        transport=_open(
            "coverartarchive",
            session_factory,
            settings,
            maximum_body_bytes=25_000_000,
            redirect_policy=COVER_ART_ARCHIVE_IMAGE_POLICY,
        ),
        # Image CDNs are independent from metadata APIs. Their bounded two-request rate avoids
        # making six already-discovered previews wait behind the conservative metadata limit.
        rate_limiter=RateLimiter(requests_per_second=_ARTWORK_IMAGE_REQUESTS_PER_SECOND),
        url_policy=COVER_ART_ARCHIVE_IMAGE_POLICY,
        request_timeout_seconds=10,
        memory_cache=_ARTWORK_IMAGE_MEMORY_CACHE,
    )
    apple_image_client = ArtworkImageClient(
        transport=_open(
            "itunes",
            session_factory,
            settings,
            maximum_body_bytes=25_000_000,
            redirect_policy=ITUNES_IMAGE_POLICY,
        ),
        rate_limiter=RateLimiter(requests_per_second=_ARTWORK_IMAGE_REQUESTS_PER_SECOND),
        url_policy=ITUNES_IMAGE_POLICY,
        request_timeout_seconds=10,
        memory_cache=_ARTWORK_IMAGE_MEMORY_CACHE,
    )
    deezer_image_client = ArtworkImageClient(
        transport=deezer_image_transport(session_factory, settings),
        rate_limiter=RateLimiter(requests_per_second=_ARTWORK_IMAGE_REQUESTS_PER_SECOND),
        url_policy=DEEZER_IMAGE_POLICY,
        request_timeout_seconds=10,
        memory_cache=_ARTWORK_IMAGE_MEMORY_CACHE,
    )
    discogs_image_client = ArtworkImageClient(
        transport=_open(
            "discogs",
            session_factory,
            settings,
            maximum_body_bytes=25_000_000,
            redirect_policy=DISCOGS_IMAGE_POLICY,
        ),
        rate_limiter=RateLimiter(requests_per_second=_ARTWORK_IMAGE_REQUESTS_PER_SECOND),
        url_policy=DISCOGS_IMAGE_POLICY,
        request_timeout_seconds=10,
        memory_cache=_ARTWORK_IMAGE_MEMORY_CACHE,
    )
    configure_shared_providers(settings)  # 0.7.94 part B: the breakers' settings
    cache = TransactionalProviderCache(session_factory)
    resolver = SecureCredentialResolver()
    optional_catalogs: list[ArtworkCatalogGateway] = []
    fallback_catalogs: list[ArtworkCatalogGateway] = []
    optional_group_covers: list[ArtworkReleaseGroupCoverGateway] = []
    contextual_gateways: list[ContextualArtworkGateway] = []
    optional_image_clients: dict[str, ArtworkImageGateway] = {}
    if settings.artwork_local_sources_enabled:
        contextual_gateways.append(LocalArtworkGateway())
        optional_image_clients["local"] = LocalArtworkImageClient()

    def json_client(
        service: str, provider: str, *, requests_per_second: float = 1.0
    ) -> JsonHttpClient:
        return JsonHttpClient(
            transport=_open(service, session_factory, settings),
            rate_limiter=_shared_rate_limiter(
                provider,
                min(settings.provider_requests_per_second, requests_per_second),
            ),
            circuit_breaker=_shared_circuit_breaker(provider, session_factory),
            request_coalescer=_shared_request_coalescer(provider),
            retry_policy=RetryPolicy(max_attempts=1),
        )

    def image_client(service: str, policy: RedirectPolicy) -> ArtworkImageClient:
        return ArtworkImageClient(
            transport=_open(
                service,
                session_factory,
                settings,
                maximum_body_bytes=25_000_000,
                redirect_policy=policy,
            ),
            rate_limiter=RateLimiter(requests_per_second=_ARTWORK_IMAGE_REQUESTS_PER_SECOND),
            url_policy=policy,
            request_timeout_seconds=10,
            memory_cache=_ARTWORK_IMAGE_MEMORY_CACHE,
        )

    # Fanart.tv reads the release group's artist from MusicBrainz first (0.7.71 part D).
    if (
        settings.fanarttv_enabled
        and settings.fanarttv_credential_ref
        and settings.musicbrainz_enabled
    ):
        optional_group_covers.append(
            FanartTvArtworkGateway(
                http_client=json_client("fanarttv", "Fanart.tv"),
                # 0.7.78: its MusicBrainz lookup on MusicBrainz's client (rate, breaker, mirror).
                musicbrainz_http_client=musicbrainz_http_client(
                    settings, session_factory, retry_policy=RetryPolicy(max_attempts=1)
                ),
                musicbrainz_base=musicbrainz_web_service(settings).base_url,
                cache=cache,
                credentials=resolver,
                credential_reference=settings.fanarttv_credential_ref,
                now=timestamp,
                cache_days=settings.cache_ttl_days,
            )
        )
        optional_image_clients["fanarttv"] = image_client("fanarttv", FANART_TV_IMAGE_POLICY)
    if settings.theaudiodb_enabled and settings.theaudiodb_credential_ref:
        optional_catalogs.append(
            TheAudioDbArtworkGateway(
                http_client=json_client("theaudiodb", "TheAudioDB"),
                cache=cache,
                credentials=resolver,
                credential_reference=settings.theaudiodb_credential_ref,
                now=timestamp,
                cache_days=settings.cache_ttl_days,
            )
        )
        optional_image_clients["theaudiodb"] = image_client("theaudiodb", THEAUDIODB_IMAGE_POLICY)
    if settings.lastfm_enabled and settings.lastfm_credential_ref:
        optional_catalogs.append(
            LastFmArtworkGateway(
                http_client=_lastfm_client(settings, session_factory),
                cache=cache,
                credentials=resolver,
                credential_reference=settings.lastfm_credential_ref,
                now=timestamp,
                cache_days=settings.cache_ttl_days,
            )
        )
        optional_image_clients["lastfm"] = image_client("lastfm", LASTFM_IMAGE_POLICY)
    if settings.brave_image_search_enabled and settings.brave_search_credential_ref:
        fallback_catalogs.append(
            BraveArtworkGateway(
                http_client=json_client("brave", "Brave Search", requests_per_second=2.0),
                cache=cache,
                credentials=resolver,
                credential_reference=settings.brave_search_credential_ref,
                now=timestamp,
                cache_days=settings.cache_ttl_days,
            )
        )
        optional_image_clients["brave"] = image_client("brave", BRAVE_IMAGE_POLICY)
    if (
        settings.artwork_plex_source_enabled
        and settings.plex_enabled
        and settings.plex_credential_ref
        and settings.plex_library_key
        and settings.plex_windows_root
        and settings.plex_server_root
    ):
        plex_token = resolver.resolve(settings.plex_credential_ref)
        if plex_token:
            plex_client = PlexClient(settings.plex_server_url, token=plex_token)
            contextual_gateways.append(
                PlexArtworkGateway(
                    plex_client,
                    PlexPathMapper(settings.plex_windows_root, settings.plex_server_root),
                    settings.plex_library_key,
                )
            )
            optional_image_clients["plex"] = PlexArtworkImageClient(plex_client)
    return ArtworkDiscoveryService(
        gateway,
        None,
        lookups_off=lookups_off(session_factory, settings),
        catalog_gateways=(*store_catalogs, *optional_catalogs),
        itunes_collection_gateway=itunes,
        fallback_catalog_gateways=tuple(fallback_catalogs),
        contextual_gateways=tuple(contextual_gateways),
        linked_release_gateways=linked_releases,
        release_group_cover_gateways=(
            *((gateway,) if settings.artwork_release_group_enabled else ()),
            *optional_group_covers,
        ),
        release_group_gateway=musicbrainz,
        album_master_gateways=album_masters,
        single_release_gateways=single_releases,
        maximum_parallel_sources=settings.artwork_max_parallel_sources,
        artist_aliases_match=_musicbrainz_artist_aliases_match(session_factory),
        # 0.7.65: the default of discover(include_linked_discogs=...).
        include_linked_discogs=settings.artwork_include_linked_discogs,
        # 0.7.69: the edition-aware ranking rules (explicit/clean, edition titles, stickers,
        # store graphics of pre-1970 singles).
        edition_ranking=settings.artwork_edition_ranking,
        # 0.7.90 (ruling an): the album's original country's front cover first.
        original_country_front=settings.artwork_original_country_front == "original_country",
        # 0.7.70: the linked Discogs releases of every single, EP and release before 1970.
        linked_discogs_for_singles=settings.artwork_linked_discogs_for_singles,
        # 0.7.87: a researched candidate's discovery asks the Discogs sources too (every
        # discovery with "always"; artwork.discover passes candidate_discogs itself), and an
        # "A / B" release is searched by its A-side.
        candidate_discogs_sources=settings.artwork_candidate_discogs_sources == "always",
        a_side_album=settings.artwork_a_side_album_search,
        # 0.7.94 (part B): a Various Artists album master of the album's own year is the
        # album's (artwork_discogs_various_artists_master).
        various_artists_masters=settings.artwork_discogs_various_artists_master == "same_year",
        # 0.7.79: a Discogs proposal's own release images (discogs_release_proof_cover).
        discogs_proof_images=(
            partial(
                discogs_proof_images,
                DiscogsReleaseGateway(
                    token=discogs_artwork_token,
                    http_client=JsonHttpClient(
                        transport=_open("discogs_search", session_factory, settings),
                        rate_limiter=_shared_rate_limiter(
                            "discogs", min(settings.provider_requests_per_second, 1.0)
                        ),
                        circuit_breaker=_shared_circuit_breaker("Discogs", session_factory),
                        request_coalescer=_shared_request_coalescer("Discogs"),
                        credential_watch=_credential_watch(
                            "discogs", discogs_artwork_token, session_factory
                        ),
                        retry_policy=RetryPolicy(max_attempts=1),
                    ),
                    cache=TransactionalProviderCache(session_factory),
                    now=timestamp,
                ),
            )
            if settings.discogs_release_proof_cover == "discogs_images"
            and settings.discogs_search_enabled
            and discogs_artwork_token
            else None
        ),
        provider_image_clients={
            "coverartarchive": cover_art_image_client,
            "itunes": apple_image_client,
            "deezer": deezer_image_client,
            "discogs": discogs_image_client,
            # 0.7.52: a reviewer-chosen local image file; discovery never offers one, so only
            # an explicit reviewer choice (artwork.embed image_path, the desktop) reaches it.
            REVIEWER_FILE_PROVIDER: ReviewerImageFileClient(),
            # 0.7.86: representative covers (artwork.discover_representative), embedded only
            # through a reviewed pin: a Wikimedia Commons image and a generated text cover.
            **representative_image_clients(saved_consent(session_factory, settings)),
            **optional_image_clients,
        },
    )


def _musicbrainz_artist_aliases_match(
    session_factory: SessionFactory,
) -> Callable[[str, str], bool]:
    """Whether one credit is a MusicBrainz alias of the other's act (0.7.24).

    The provider alias graph research recorded ("P!nk"/"Pink", a transliterated name) keeps a
    catalog's album of the candidate's own act from counting as another act's. A name that more
    than one identity owns resolves to no aliases (fail closed: the cover is not recommended).
    """

    def aliases_match(album_artist: str, artist: str) -> bool:
        try:
            with session_factory() as session:
                repository = IdentificationWorkRepository(session)
                return any(
                    plain_artist_similarity(alias, other) >= 0.85
                    for name, other in ((album_artist, artist), (artist, album_artist))
                    for alias in repository.provider_artist_aliases_for_name(
                        provider="musicbrainz", alias=name
                    )
                )
        except SQLAlchemyError:
            return False

    return aliases_match


def acoustid_lookup_ready(
    session_factory: SessionFactory, settings: UserSettings
) -> Callable[[], bool] | None:
    """Whether AcoustID may be asked again for the lookups it refused (0.8.x unreleased).

    ``LibraryProcessingService``'s ``fingerprint_lookup_ready``: online lookups and AcoustID are
    on, both keys are available, the shared cooldown is closed and AcoustID has accepted or has
    yet to see the keys. None without AcoustID. Keys are read at the point of use.
    """

    if (
        not settings.online_lookup_enabled
        or not settings.acoustid_enabled
        or not settings.musicbrainz_enabled
        or not application_key_configured(settings.acoustid_credential_ref)
    ):
        return None
    reference = settings.acoustid_credential_ref
    cache = TransactionalProviderCache(session_factory)
    breaker = _shared_circuit_breaker("AcoustID", session_factory)

    def ready() -> bool:
        credentials = SecureCredentialResolver()
        try:
            client_key = resolve_acoustid_client_key(credentials, reference)
            user_key = resolve_acoustid_user_key(credentials)
        except (CredentialResolutionError, ProviderBlockedError):
            return False
        if user_key is None or _cooldown_remaining(breaker) > 0:
            return False
        return CREDENTIALS.retry_ready(
            "acoustid", acoustid_lookup_key_identity(client_key, user_key), cache=cache
        )

    return ready


def create_acoustid_contribution_gateway(
    session_factory: SessionFactory, settings: UserSettings
) -> AcoustIdContributionGateway:
    """Use the lookup quota, but never retry or coalesce a submission."""
    http = JsonHttpClient(
        transport=_open(
            "acoustid_contribution", session_factory, settings, maximum_body_bytes=4096
        ),
        rate_limiter=_shared_rate_limiter("acoustid", acoustid_rate(settings)),
        retry_policy=RetryPolicy(max_attempts=1),
        error_reason=acoustid_error_reason,
    )
    return AcoustIdContributionGateway(http, SecureCredentialResolver())


def create_acoustid_link_gateway(
    settings: UserSettings, consent: Consent | None
) -> AcoustIdLinkGateway:
    """Share the lookup quota and send each link request once."""
    return AcoustIdLinkGateway(
        JsonHttpClient(
            transport=open_transport("acoustid", consent, maximum_body_bytes=4096),
            rate_limiter=_shared_rate_limiter("acoustid", acoustid_rate(settings)),
            retry_policy=RetryPolicy(max_attempts=1),
            error_reason=acoustid_error_reason,
        )
    )


def create_identification_service(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    now: Callable[[], datetime] | None = None,
) -> IdentificationService:
    """Build a worker-owned provider runtime from validated non-secret settings."""
    if not settings.online_lookup_enabled:
        raise ValueError("Online identification is disabled in Settings.")
    if not settings.acoustid_enabled or not settings.musicbrainz_enabled:
        raise ValueError("AcoustID and MusicBrainz must both be enabled for identification.")
    if not application_key_configured(settings.acoustid_credential_ref):
        raise ValueError(
            "Store the AcoustID application API key in Settings > Identification and research "
            "> Online sources first."
        )

    timestamp = _utc_now if now is None else now
    cache = TransactionalProviderCache(session_factory)
    acoustid_http = JsonHttpClient(
        transport=_open("acoustid", session_factory, settings),
        rate_limiter=_shared_rate_limiter("acoustid", acoustid_rate(settings)),
        circuit_breaker=_shared_circuit_breaker("AcoustID", session_factory),
        request_coalescer=_shared_request_coalescer("AcoustID"),
        # 0.8.x (unreleased): a rejected key (AcoustID error 4) is told from a refused file.
        error_reason=acoustid_error_reason,
    )
    musicbrainz_http = musicbrainz_http_client(settings, session_factory)
    acoustid = AcoustIdGateway(
        http_client=acoustid_http,
        cache=cache,
        credentials=SecureCredentialResolver(),
        credential_reference=settings.acoustid_credential_ref,
        now=timestamp,
        cache_days=settings.cache_ttl_days,
    )
    musicbrainz = MusicBrainzGateway(
        research_fields=ResearchFields.from_settings(settings),
        http_client=musicbrainz_http,
        cache=cache,
        now=timestamp,
        cache_days=settings.cache_ttl_days,
        fixed_id_cache_days=musicbrainz_fixed_id_cache_days(settings),
        base_url=musicbrainz_web_service(settings).base_url,
        browse_time_limit_seconds=float(settings.musicbrainz_browse_time_limit_seconds),
    )
    return IdentificationService(
        session_factory=session_factory,
        acoustid=acoustid,
        musicbrainz=musicbrainz,
        now=timestamp,
        original_album_policy=settings.original_album_policy,
        featured_artist_policy=settings.featured_artist_policy,
        featured_artist_join_style=settings.featured_artist_join_style,
        written_twin_checks=settings.written_twin_checks,
        album_title_source=settings.album_title_source,
        plain_punctuation=settings.research_punctuation == "plain",
        lookups_off=lookups_off(session_factory, settings, musicbrainz=True, acoustid=True),
    )


def create_wikidata_gateway(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    now: Callable[[], datetime] | None = None,
    service: str = "wikidata",
) -> WikidataGateway:
    """Share the Deep Research request budget with the separate Review lookup."""
    return WikidataGateway(
        http_client=JsonHttpClient(
            transport=_open(service, session_factory, settings),
            rate_limiter=_shared_rate_limiter(
                "wikidata", min(settings.provider_requests_per_second, 1.0)
            ),
            circuit_breaker=_shared_circuit_breaker("Wikidata", session_factory),
            request_coalescer=_shared_request_coalescer("Wikidata"),
            retry_policy=RetryPolicy(max_attempts=1),
        ),
        cache=TransactionalProviderCache(session_factory),
        now=_utc_now if now is None else now,
        cache_days=settings.cache_ttl_days,
    )


def create_deep_research_service(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    now: Callable[[], datetime] | None = None,
) -> DeepResearchService:
    """Build cue-driven research without requiring an AcoustID credential."""

    if not settings.online_lookup_enabled:
        raise ValueError(LOOKUPS_OFF)
    if not settings.musicbrainz_enabled:
        raise ValueError("MusicBrainz must be enabled for Deep Research.")
    timestamp = _utc_now if now is None else now
    cache = TransactionalProviderCache(session_factory)
    web_service = musicbrainz_web_service(settings)
    musicbrainz_breaker = _shared_circuit_breaker(web_service.name, session_factory)
    musicbrainz = MusicBrainzGateway(
        research_fields=ResearchFields.from_settings(settings),
        http_client=musicbrainz_http_client(
            settings, session_factory, retry_policy=RetryPolicy(max_attempts=1)
        ),
        cache=cache,
        now=timestamp,
        cache_days=settings.cache_ttl_days,
        fixed_id_cache_days=musicbrainz_fixed_id_cache_days(settings),
        base_url=web_service.base_url,
        browse_time_limit_seconds=float(settings.musicbrainz_browse_time_limit_seconds),
    )
    wikidata = create_wikidata_gateway(session_factory, settings, now=timestamp)
    apple_catalog = ItunesOriginalAlbumGateway(
        http_client=JsonHttpClient(
            transport=_open("itunes", session_factory, settings),
            rate_limiter=_shared_rate_limiter("itunes", itunes_rate(settings)),
            circuit_breaker=_shared_circuit_breaker("Apple iTunes", session_factory),
            request_coalescer=_shared_request_coalescer("Apple iTunes"),
            retry_policy=RetryPolicy(max_attempts=1),
        ),
        cache=cache,
        now=timestamp,
        cache_days=settings.cache_ttl_days,
    )
    # Deezer shares the artwork search's rate budget; Discogs is opt-in and needs a token.
    catalogs: list[OriginalAlbumGateway] = [wikidata, apple_catalog]
    if settings.deezer_enabled:
        catalogs.append(
            DeezerOriginalAlbumGateway(
                http_client=deezer_http_client(session_factory, settings, now=timestamp),
                cache=cache,
                now=timestamp,
                cache_days=settings.cache_ttl_days,
            )
        )
    # Discogs is asked after the other catalogs, and only when its master search or tracklist
    # can still add proof (P7): see deep_research_service._discogs_may_add_proof.
    discogs_catalog: DiscogsOriginalAlbumGateway | None = None
    discogs_token = _discogs_token(settings) if settings.discogs_search_enabled else None
    if discogs_token:
        discogs_catalog = DiscogsOriginalAlbumGateway(
            token=discogs_token,
            http_client=JsonHttpClient(
                transport=_open("discogs_search", session_factory, settings),
                rate_limiter=_shared_rate_limiter(
                    "discogs", min(settings.provider_requests_per_second, 1.0)
                ),
                circuit_breaker=_shared_circuit_breaker("Discogs", session_factory),
                request_coalescer=_shared_request_coalescer("Discogs"),
                credential_watch=_credential_watch("discogs", discogs_token, session_factory),
                retry_policy=RetryPolicy(max_attempts=1),
            ),
            cache=cache,
            now=timestamp,
            cache_days=settings.cache_ttl_days,
        )
    # 0.7.79 (roadmap 23): one Discogs master or release per request, through Discogs' limiter.
    discogs_release = (
        None
        if not discogs_token or settings.discogs_release_proof == "off"
        else DiscogsReleaseGateway(
            token=discogs_token,
            http_client=JsonHttpClient(
                transport=_open("discogs_search", session_factory, settings),
                rate_limiter=_shared_rate_limiter(
                    "discogs", min(settings.provider_requests_per_second, 1.0)
                ),
                circuit_breaker=_shared_circuit_breaker("Discogs", session_factory),
                request_coalescer=_shared_request_coalescer("Discogs"),
                credential_watch=_credential_watch("discogs", discogs_token, session_factory),
                retry_policy=RetryPolicy(max_attempts=1),
            ),
            cache=cache,
            now=timestamp,
        )
    )
    # 0.7.79 (roadmap 24): MusicBrainz work relationships, through the same MusicBrainz client
    # (0.7.78: musicbrainz.org or the mirror, one shared limiter, breaker and coalescer).
    musicbrainz_works = (
        None
        if settings.credit_model_work_lookups == "off"
        or settings.credit_model_composer_artist == "off"
        else MusicBrainzWorkCreditsGateway(
            http_client=musicbrainz_http_client(
                settings, session_factory, retry_policy=RetryPolicy(max_attempts=1)
            ),
            cache=cache,
            now=timestamp,
            cache_days=musicbrainz_fixed_id_cache_days(settings) or 180,
            base_url=web_service.base_url,
        )
    )
    # 0.7.84 (ruling s): a singer's bands (MusicBrainz "member of band"), through the same client;
    # 0.7.90 (ruling ap): a soloist's bands too.
    # 0.7.91 (ruling bg): the act's country, from the same artist lookup.
    musicbrainz_bands = (
        None
        if settings.album_choice_band_credit == "off"
        and settings.album_choice_solo_single_band_tag != "soloist"
        and settings.album_choice_debut_edition_country == "earliest_date"
        else MusicBrainzBandMembershipGateway(
            http_client=musicbrainz_http_client(
                settings, session_factory, retry_policy=RetryPolicy(max_attempts=1)
            ),
            cache=cache,
            now=timestamp,
            cache_days=musicbrainz_fixed_id_cache_days(settings) or 180,
            base_url=web_service.base_url,
        )
    )
    # 0.7.90 (ruling ah): the tracks' credits of a soundtrack credited to Various Artists.
    musicbrainz_release_credits = (
        None
        if settings.album_choice_va_soundtrack_lead_act != "lead_act_album"
        else MusicBrainzReleaseCreditsGateway(
            http_client=musicbrainz_http_client(
                settings, session_factory, retry_policy=RetryPolicy(max_attempts=1)
            ),
            cache=cache,
            now=timestamp,
            cache_days=musicbrainz_fixed_id_cache_days(settings) or 180,
            base_url=web_service.base_url,
        )
    )
    hard_track_evidence = _hard_track_evidence(
        settings,
        session_factory,
        cache=cache,
        now=timestamp,
        musicbrainz_base_url=web_service.base_url,
        musicbrainz=musicbrainz,
        discogs=discogs_catalog,
    )
    exact_editions = (
        MusicBrainzTracklistGateway(
            http_client=musicbrainz_http_client(
                settings, session_factory, retry_policy=RetryPolicy(max_attempts=1)
            ),
            base_url=web_service.base_url,
            now=timestamp,
            cache=cache,
            cache_days=musicbrainz_fixed_id_cache_days(settings) or 180,
        )
        if settings.research_exact_edition == "on"
        else None
    )
    # 0.8.58: matching Discogs styles as genre proposals (off by default). It reads the release
    # that research's Discogs exact-edition link proves, through the same Discogs gateway.
    style_genres = None
    if settings.genre_discogs_style_proposals and discogs_release is not None:
        from beatneat.application.discogs_style_genres import DiscogsStyleGenres

        style_genres = DiscogsStyleGenres(
            gateway=discogs_release, session_factory=session_factory, settings=settings
        )
    return DeepResearchService(
        session_factory=session_factory,
        musicbrainz=musicbrainz,
        original_album_web=CombinedOriginalAlbumGateway(*catalogs),
        discogs_catalog=discogs_catalog,
        discogs_release=discogs_release,
        discogs_proof_policy=discogs_proof_policy(settings),
        credit_model_policy=credit_model_policy(settings),
        musicbrainz_works=musicbrainz_works,
        musicbrainz_bands=musicbrainz_bands,
        musicbrainz_release_credits=musicbrainz_release_credits,
        now=timestamp,
        lookups_off=lookups_off(session_factory, settings, musicbrainz=True),
        provider_cooldown_remaining=lambda: _cooldown_remaining(musicbrainz_breaker),
        # 0.7.94 (part B, A1): how long one track waits out provider outages in all.
        outage_wait_seconds=float(settings.deep_research_outage_wait_seconds),
        original_album_policy=settings.original_album_policy,
        featured_artist_policy=settings.featured_artist_policy,
        featured_artist_join_style=settings.featured_artist_join_style,
        album_choice_policy=album_choice_policy(settings),
        written_twin_checks=settings.written_twin_checks,
        embedded_identity_conflict=settings.research_embedded_identity_conflict,
        trusted_tag_folders=settings.trusted_tag_folders,
        plain_punctuation=settings.research_punctuation == "plain",
        generic_folders=generic_folder_names(
            settings.library_container_folders, settings.intake_folders
        ),
        hard_track_evidence=hard_track_evidence,
        exact_edition_gateway=exact_editions,
        # 0.8.37 part AC2: every fingerprint match's releases reach the album-choice rules.
        fingerprint_leads=settings.research_fingerprint_leads,
        discogs_style_genres=style_genres,
        # 0.8.62 (plugins that propose): the evidence plugin sources stored for the track, while
        # Plugins allowed and Plugin evidence in Deep Research are on.
        plugin_evidence=plugin_evidence_step(settings, session_factory),
    )


def _hard_track_evidence(
    settings: UserSettings,
    session_factory: SessionFactory,
    *,
    cache: Any,
    now: Callable[[], datetime],
    musicbrainz_base_url: str,
    musicbrainz: Any = None,
    discogs: Any = None,
) -> Any:
    """0.8.37 part AC: the hard-track evidence step, or None while every source is off.

    0.8.37 part AC2: ``discogs`` (the Discogs catalogue research asks when
    ``discogs_search_enabled`` and its token are set) gives its master years to the first-edition
    dates. Apple is the only store asked. Deezer is
    not used for identification (0.8.59 retired ``research_catalog_identity_evidence``'s
    ``apple_deezer``).
    """

    from beatneat.application.ai_evidence import research_source
    from beatneat.application.hard_track_runtime import (
        any_source_enabled,
        build_hard_track_evidence,
    )

    # 0.8.37 part AI: stored AI answers count as a source once any is stored.
    if not any_source_enabled(settings) and research_source(session_factory, settings) is None:
        return None
    apple = None
    stores = settings.research_catalog_identity_evidence
    if stores != "off" or settings.research_catalog_first_edition_date == "review":
        from beatneat.providers.store_songs import (
            APPLE_MAX_REQUESTS_PER_SECOND,
            AppleSongSearch,
        )

        apple = AppleSongSearch(
            http_client=JsonHttpClient(
                transport=_open("itunes", session_factory, settings),
                rate_limiter=_apple_song_limiter(settings, APPLE_MAX_REQUESTS_PER_SECOND),
                circuit_breaker=_shared_circuit_breaker("Apple iTunes", session_factory),
                retry_policy=RetryPolicy(max_attempts=1),
            ),
            now=now,
            cache=cache,
            cache_days=settings.cache_ttl_days,
        )
    tracklists = None
    if settings.research_album_sequence_evidence == "on":
        tracklists = MusicBrainzTracklistGateway(
            http_client=musicbrainz_http_client(
                settings, session_factory, retry_policy=RetryPolicy(max_attempts=1)
            ),
            base_url=musicbrainz_base_url,
            now=now,
            cache=cache,
            cache_days=musicbrainz_fixed_id_cache_days(settings) or 180,
        )
    live_music_archive = None
    if settings.research_live_music_archive == "on":
        from beatneat.providers.internet_archive import LiveMusicArchiveGateway

        live_music_archive = LiveMusicArchiveGateway(
            http_client=JsonHttpClient(
                transport=_open(
                    "internet_archive", session_factory, settings, maximum_body_bytes=8_000_000
                ),
                rate_limiter=_shared_rate_limiter("internet-archive", 1.0),
                circuit_breaker=_shared_circuit_breaker("Internet Archive", session_factory),
                retry_policy=RetryPolicy(max_attempts=1),
            ),
            now=now,
            cache=cache,
            cache_days=settings.cache_ttl_days,
        )
    lrclib = transcriber = None
    if settings.research_lyrics_evidence == "lrclib":
        from beatneat.application.content_speech import SpeechSettings, transcriber_for

        lrclib = create_lrclib_gateway(session_factory, settings, now=now)
        transcriber = transcriber_for(
            settings.content_speech_recognition, SpeechSettings.of(settings)
        )
    return build_hard_track_evidence(
        settings,
        session_factory,
        apple=apple,
        discogs=discogs,
        tracklists=tracklists,
        live_music_archive=live_music_archive,
        lrclib=lrclib,
        transcriber=transcriber,
        musicbrainz=musicbrainz,
        now=now,
    )


def create_musicbrainz_artist_profile_gateway(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    now: Callable[[], datetime] | None = None,
    best_effort_cache: bool = False,
) -> MusicBrainzArtistProfileGateway | None:
    """0.7.98 part B: the MusicBrainz artist lookups the Plex agent-match identity
    check weighs (name, disambiguation, country, areas, active years); ``None`` when online
    lookups or MusicBrainz are off. Through the shared MusicBrainz client (one limiter, breaker
    and coalescer; the mirror when configured). 0.8.61: ``best_effort_cache`` (the Missing
    albums report's artist search) leaves an answer to this run when a read-only database
    refuses its cache write."""

    if not settings.online_lookup_enabled or not settings.musicbrainz_enabled:
        return None
    web_service = musicbrainz_web_service(settings)
    cache: Any = TransactionalProviderCache(session_factory)
    if best_effort_cache:
        from beatneat.application.missing_albums import BestEffortCache

        cache = BestEffortCache(cache)
    return MusicBrainzArtistProfileGateway(
        http_client=musicbrainz_http_client(
            settings, session_factory, retry_policy=RetryPolicy(max_attempts=1)
        ),
        cache=cache,
        now=_utc_now if now is None else now,
        cache_days=musicbrainz_fixed_id_cache_days(settings) or 180,
        base_url=web_service.base_url,
        aliases_never_expire=musicbrainz_fixed_id_cache_days(settings) is None,
    )


def create_musicbrainz_discography_gateway(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    now: Callable[[], datetime] | None = None,
) -> Any:
    """0.8.61: an artist's release groups for the Missing albums report, page by page
    (``providers/musicbrainz_discography``); ``None`` when online lookups or MusicBrainz are off.
    Through the shared MusicBrainz client (the mirror when configured, else musicbrainz.org at
    its rate limit). A page is cached for ``cache_ttl_days``; a cache write a read-only database
    refuses leaves the page to this run only."""

    if not settings.online_lookup_enabled or not settings.musicbrainz_enabled:
        return None
    from beatneat.application.missing_albums import BestEffortCache
    from beatneat.providers.musicbrainz_discography import MusicBrainzDiscographyGateway

    web_service = musicbrainz_web_service(settings)
    return MusicBrainzDiscographyGateway(
        http_client=musicbrainz_http_client(
            settings, session_factory, retry_policy=RetryPolicy(max_attempts=1)
        ),
        cache=BestEffortCache(TransactionalProviderCache(session_factory)),
        now=_utc_now if now is None else now,
        cache_days=settings.cache_ttl_days,
        base_url=web_service.base_url,
        browse_time_limit_seconds=float(settings.musicbrainz_browse_time_limit_seconds),
    )


def _discogs_token(settings: UserSettings) -> str | None:
    """The stored Discogs personal access token, or None; never logged (0.7.11)."""

    if not settings.discogs_credential_ref:
        return None
    try:
        return SecureCredentialResolver().resolve(settings.discogs_credential_ref)
    except CredentialResolutionError:
        return None


def _utc_now() -> datetime:
    return datetime.now(UTC)


def representative_image_clients(
    consent: Consent | None = None,
) -> dict[str, ArtworkImageGateway]:
    """0.7.86: the image clients of representative covers' own providers.

    ``wikimedia``: Commons renditions on upload/thumb.wikimedia.org (one request per second, the
    shared validated-image memory cache); ``generated``: a text cover drawn from its address.
    """

    from beatneat.providers.generated_cover import GENERATED_PROVIDER, GeneratedCoverImageClient
    from beatneat.providers.wikimedia import WIKIMEDIA_IMAGE_POLICY, WIKIMEDIA_PROVIDER

    return {
        WIKIMEDIA_PROVIDER: ArtworkImageClient(
            transport=open_transport(
                "wikimedia",
                consent,
                maximum_body_bytes=25_000_000,
                redirect_policy=WIKIMEDIA_IMAGE_POLICY,
            ),
            rate_limiter=_shared_rate_limiter("wikimedia-images", 1.0),
            url_policy=WIKIMEDIA_IMAGE_POLICY,
            request_timeout_seconds=15,
            memory_cache=_ARTWORK_IMAGE_MEMORY_CACHE,
        ),
        GENERATED_PROVIDER: GeneratedCoverImageClient(),
    }


def create_representative_artwork_service(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    now: Callable[[], datetime] | None = None,
) -> RepresentativeArtworkService:
    """0.7.86: representative cover discovery (application/representative_runtime.py)."""

    from beatneat.application.representative_runtime import (
        build_representative_artwork_service,
    )

    return build_representative_artwork_service(session_factory, settings, now=now)
