"""Bounded artwork discovery and full-resolution retrieval orchestration."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from inspect import signature
from io import BytesIO
from pathlib import Path
from time import monotonic
from typing import Any, Final, Literal, Protocol, cast

from mutagen import MutagenError
from PIL import Image, UnidentifiedImageError

from beatneat.application import phase_timing
from beatneat.application.lookup_consent import UNREADABLE, LookupsOff
from beatneat.application.proposal_quality import (
    credits_name_same_act,
    tag_artist_names_no_act,
    tags_name_another_act,
)
from beatneat.application.release_policy import looks_like_compilation_title
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.domain.album_title import (
    album_title_key,
    album_title_keys,
    album_titles_match,
    base_album_title,
    main_album_title,
    presented_album_title,
)
from beatneat.domain.artwork_edition import (
    PRE_LP_LAST_YEAR,
    EditionAdvisory,
    SingleReleaseKind,
    a_side_title,
    explicitness_from_text,
    single_release_kind,
    sticker_comment,
)
from beatneat.domain.curation_rules_0791 import is_two_title_lp
from beatneat.domain.outgoing_text import song_fact
from beatneat.providers.artwork import (
    ArtworkImageBytes,
    ArtworkImageClient,
)
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease
from beatneat.providers.discogs import (
    discogs_searched_image,
    discogs_various_artists_master,
)
from beatneat.providers.http import (
    ObservedCancellation,
    ProviderHttpError,
    ProviderResponseError,
    ProviderResponseSizeError,
    current_limiter_caller,
    tagged_cancellation,
)
from beatneat.providers.itunes import itunes_collection_number
from beatneat.providers.outgoing import LOOKUPS_OFF
from beatneat.providers.presence import ProviderAwayError

_MAX_CANDIDATES = 12
_MAX_THUMBNAIL_BYTES = 3_000_000
_MAX_FULL_IMAGE_BYTES = 25_000_000
TOO_LARGE_RENDITION: Final = "larger than the image size limit"
_MAXIMUM_PREVIEW_BYTES_TOTAL = 12_000_000
_MAX_ALBUM_EDITION_LOOKUPS = 8
# 0.7.79: the release IDs of Discogs proof proposals (application/discogs_proof.py).
_DISCOGS_PROOF_RELEASE_PREFIXES = ("discogs-release-", "discogs-master-")
_MAX_LINKED_RELEASE_LOOKUPS = 3
_MAX_PARALLEL_ARTWORK_SOURCES = 6
_MIN_STRUCTURED_ARTWORK_CHOICES = 3
_DEFAULT_INTERACTIVE_SEARCH_SECONDS = 55.0


class ArtworkDiscoveryCancelled(RuntimeError):
    """Raised at deterministic cooperative artwork cancellation checkpoints."""


class CoverArtReleaseGateway(Protocol):
    def release(
        self,
        release_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> CoverArtRelease: ...


class ArtworkCatalogGateway(Protocol):
    provider_name: str

    def search(
        self,
        *,
        artist: str,
        album: str | None,
        title: str | None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]: ...


class _BoundDiscogsProofGateway:
    """A Discogs proposal's own release images as a catalog source (0.7.79)."""

    provider_name = "Discogs release proof"

    def __init__(
        self,
        images: Callable[[str, Callable[[], bool] | None], tuple[CoverArtImage, ...]],
        release: str,
    ) -> None:
        self._images = images
        self._release = release

    def search(
        self,
        *,
        artist: str,
        album: str | None,
        title: str | None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]:
        del artist, album, title
        return self._images(self._release, is_cancelled)


class ContextualArtworkGateway(Protocol):
    """Artwork from the file's own context: its folder and siblings, its current Plex album.

    ``album_artist`` (0.7.35) is the candidate's album artist; a gateway without the keyword is
    called without it.
    """

    provider_name: str

    def search_context(
        self,
        *,
        source_path: Path,
        artist: str,
        album: str | None,
        title: str | None,
        is_cancelled: Callable[[], bool] | None = None,
        album_artist: str | None = None,
    ) -> tuple[CoverArtImage, ...]: ...


class ExactCollectionArtworkGateway(Protocol):
    provider_name: str

    def lookup_collection(
        self,
        collection_id: int,
        *,
        artist: str,
        album: str,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]: ...


@dataclass(slots=True)
class _BoundCollectionGateway:
    gateway: ExactCollectionArtworkGateway
    collection_id: int
    provider_name: str = "Apple iTunes"

    def search(
        self,
        *,
        artist: str,
        album: str | None,
        title: str | None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]:
        if not album:
            raise ValueError("Exact collection artwork requires an album.")
        return self.gateway.lookup_collection(
            self.collection_id, artist=artist, album=album, is_cancelled=is_cancelled
        )


class ArtworkImageGateway(Protocol):
    def fetch(
        self,
        url: str,
        *,
        maximum_bytes: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ArtworkImageBytes: ...


class ArtworkReleaseGroupGateway(Protocol):
    provider_name: str

    def release_ids(
        self,
        release_group_id: str,
        *,
        limit: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[str, ...]: ...

    def search_release_group_ids(
        self,
        *,
        artist: str,
        album: str,
        limit: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[str, ...]: ...


class ArtworkReleaseGroupCoverGateway(Protocol):
    provider_name: str

    def release_group_artwork(
        self,
        release_group_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]: ...


class LinkedArtworkGateway(Protocol):
    provider_name: str

    def release_artwork(
        self,
        release_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]: ...


class AlbumMasterArtworkGateway(Protocol):
    """A catalog of album masters searched by artist and album title (0.7.30: Discogs)."""

    provider_name: str

    def search_album(
        self,
        *,
        artist: str,
        album: str,
        year: int | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]: ...


class SingleReleaseArtworkGateway(Protocol):
    """The releases of a single or an EP searched by artist and song title (0.7.70: Discogs
    7-inch, 10-inch, 45 and 78 rpm releases). 0.7.71: the release's own country (``country``,
    ranked first) and its kind (``kind`` "single" or "ep") are passed to a gateway that takes
    them."""

    provider_name: str

    def search_single(
        self,
        *,
        artist: str,
        title: str,
        year: int | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]: ...


class ReviewerAlbumSearchHit(Protocol):
    """A release group an album search found (``MusicBrainzAlbumSearchHit``, 0.7.30)."""

    @property
    def release_group_id(self) -> str: ...

    @property
    def title(self) -> str: ...

    @property
    def artist_credit(self) -> str: ...

    @property
    def primary_type(self) -> str | None: ...

    @property
    def secondary_types(self) -> tuple[str, ...]: ...

    @property
    def first_release_date(self) -> str | None: ...

    @property
    def year(self) -> int | None: ...


class ReviewerAlbumRelease(Protocol):
    """An official release of a release group (``MusicBrainzDatedRelease``, 0.7.30)."""

    @property
    def release_id(self) -> str: ...

    @property
    def title(self) -> str: ...

    @property
    def date(self) -> str | None: ...

    @property
    def has_front(self) -> bool | None: ...

    @property
    def year(self) -> int | None: ...


@dataclass(frozen=True, slots=True)
class ReviewerAlbumEditions:
    """The MusicBrainz album a reviewer named and its original editions' covers (0.7.30).

    ``release_group_ids`` are the matched album groups, ``original_release_ids`` their earliest
    official editions (date order) and ``images`` the Cover Art Archive fronts of those
    editions. ``summary`` says what was found, for the source outcome. ``album_group`` is
    whether a matched group is an Album (not only a single or EP of the album's title).
    """

    release_group_ids: tuple[str, ...] = ()
    original_release_ids: tuple[str, ...] = ()
    images: tuple[CoverArtImage, ...] = ()
    failed: bool = False
    summary: str = ""
    album_group: bool = False


@dataclass(frozen=True, slots=True)
class ArtworkCandidate:
    """One exact-release candidate and its optional bounded preview bytes.

    ``another_act`` (0.7.24): the provider names another act than the Review candidate's artist
    as the album's artist, for a candidate without MusicBrainz release context, whose catalog
    search matched the album by title (Acappella's "Find Your Way" for Gabrielle's). Such a
    cover ranks after the act's own front covers and is never recommended, so Full Auto does not
    embed it; a reviewer can still choose it.
    """

    image: CoverArtImage
    thumbnail: ArtworkImageBytes | None
    another_act: bool = False
    # 0.7.70 (roadmap 13): why the image is not the release's original artwork: "store_graphic",
    # a store's (Apple, Deezer) image of a single, EP or release before 1970 whose design no
    # image of the release itself (Cover Art Archive, Discogs) shows: a modern graphic, not the
    # sleeve. It is still offered (and recommended when nothing else is); None otherwise.
    non_original: str | None = None


@dataclass(frozen=True, slots=True)
class ArtworkSourceOutcome:
    """Sanitized terminal state for one explicitly configured source."""

    source: str
    # 0.9.10: "away" is a source that has refused everything for days (providers.presence). It
    # wasn't asked, and the search isn't incomplete because of it.
    state: Literal["succeeded", "no_match", "failed", "away"]
    summary: str

    @classmethod
    def of_failure(
        cls, source: str, error: BaseException | None, summary: str
    ) -> ArtworkSourceOutcome:
        """A source that gave no answer: away when ``error`` says so, otherwise failed."""

        if isinstance(error, ProviderAwayError):
            return cls(source, "away", str(error))
        return cls(source, "failed", summary)


@dataclass(frozen=True, slots=True)
class ArtworkCollectionBinding:
    """Exact catalog identity retained with previews and checked again before a write."""

    release_id: str
    artist: str
    album: str


@dataclass(frozen=True, slots=True)
class ArtworkDiscovery:
    """Ranked multi-source artwork candidates for one immutable Review context."""

    release: CoverArtRelease | None
    candidates: tuple[ArtworkCandidate, ...]
    context_id: str | None = None
    sources: tuple[str, ...] = ("Cover Art Archive",)
    source_outcomes: tuple[ArtworkSourceOutcome, ...] = ()
    collection_binding: ArtworkCollectionBinding | None = None
    # 0.7.70 (roadmap 13): why the linked Discogs releases were asked: "requested"
    # (include_linked_discogs or artwork_include_linked_discogs), "single", "ep" or "pre_1970"
    # (artwork_linked_discogs_for_singles), "few_covers" (fewer than three covers); None when
    # they were not asked.
    linked_discogs_reason: str | None = None

    @property
    def identity(self) -> str:
        if self.context_id:
            return self.context_id
        if self.release is not None:
            return self.release.release_id
        raise ValueError("Artwork discovery has no immutable context identity.")


def a_side_search_title(
    album: str | None,
    *,
    release_types: tuple[str, ...] = (),
    release_track_total: int | None = None,
    enabled: bool = True,
) -> str | None:
    """The A-side a release titled "A-Side / B-Side" is searched by as a single (0.7.87), or None.

    0.7.91 (the AGREE shortcut): an album titled after two songs with more than four
    tracks ("Tell Me / The Mountain's High", twelve tracks) is an LP: its sleeve is not searched as
    the A-side's single. MusicBrainz's Album type alone proves nothing (a 78 is often catalogued
    as an album)."""

    if not enabled:
        return None
    if is_two_title_lp(album, release_track_total):
        return None
    return a_side_title(album)


class ArtworkDiscoveryService:
    """Combine normalized CAA metadata with bounded thumbnail retrieval."""

    def __init__(
        self,
        gateway: CoverArtReleaseGateway,
        image_client: ArtworkImageClient | None,
        *,
        catalog_gateways: tuple[ArtworkCatalogGateway, ...] = (),
        itunes_collection_gateway: ExactCollectionArtworkGateway | None = None,
        fallback_catalog_gateways: tuple[ArtworkCatalogGateway, ...] = (),
        contextual_gateways: tuple[ContextualArtworkGateway, ...] = (),
        linked_release_gateways: tuple[LinkedArtworkGateway, ...] = (),
        release_group_cover_gateways: tuple[ArtworkReleaseGroupCoverGateway, ...] = (),
        release_group_gateway: ArtworkReleaseGroupGateway | None = None,
        album_master_gateways: tuple[AlbumMasterArtworkGateway, ...] = (),
        single_release_gateways: tuple[SingleReleaseArtworkGateway, ...] = (),
        provider_image_clients: Mapping[str, ArtworkImageGateway] | None = None,
        maximum_candidates: int = _MAX_CANDIDATES,
        maximum_candidates_per_source: int | None = None,
        maximum_preview_bytes_total: int = _MAXIMUM_PREVIEW_BYTES_TOTAL,
        maximum_search_seconds: float = _DEFAULT_INTERACTIVE_SEARCH_SECONDS,
        maximum_parallel_sources: int = _MAX_PARALLEL_ARTWORK_SOURCES,
        monotonic_clock: Callable[[], float] = monotonic,
        artist_aliases_match: Callable[[str, str], bool] | None = None,
        mark_another_act: bool = True,
        include_linked_discogs: bool = False,
        edition_ranking: bool = True,
        original_country_front: bool = True,
        linked_discogs_for_singles: bool = False,
        candidate_discogs_sources: bool = False,
        a_side_album: bool = False,
        discogs_proof_images: Callable[[str, Callable[[], bool] | None], tuple[CoverArtImage, ...]]
        | None = None,
        various_artists_masters: bool = True,
        lookups_off: LookupsOff | None = None,
    ) -> None:
        """``artist_aliases_match(album_artist, artist)`` (0.7.24) tells whether a provider's
        album artist is a known alias of the candidate's act (the MusicBrainz alias graph);
        ``mark_another_act`` is off only for an exact, verified catalog collection.
        ``album_master_gateways`` (0.7.30) search album masters (Discogs) for a reviewer-supplied
        album whose original edition has no Cover Art Archive front.
        ``include_linked_discogs`` (0.7.65, setting ``artwork_include_linked_discogs``) is the
        default of :meth:`discover`'s option of the same name. ``edition_ranking`` (0.7.69,
        setting ``artwork_edition_ranking``) turns the edition-aware ranking rules on.
        ``linked_discogs_for_singles`` (0.7.70, setting ``artwork_linked_discogs_for_singles``)
        asks the linked Discogs releases of every single, EP and release before 1970, and
        ``single_release_gateways`` (0.7.70, setting ``artwork_discogs_single_search``) search
        a single's or an EP's own 7-inch and 78 rpm releases. ``various_artists_masters`` (0.7.94,
        part B; setting ``artwork_discogs_various_artists_master`` ``same_year``)
        offers a Discogs album master credited to Various Artists that carries the album's title
        and was first released in the album's year as the album's own (an act-presented
        compilation: Baz Luhrmann's "Something for Everybody", master 278046), the master search
        asked as free text too; off, such a master is another act's (0.7.24)."""

        if maximum_candidates < 1 or maximum_candidates > _MAX_CANDIDATES:
            raise ValueError(
                f"Artwork discovery allows between 1 and {_MAX_CANDIDATES} candidates."
            )
        per_source_limit = (
            min(6, maximum_candidates)
            if maximum_candidates_per_source is None
            else maximum_candidates_per_source
        )
        if per_source_limit < 1 or per_source_limit > maximum_candidates:
            raise ValueError("Artwork per-source limit must fit within the total candidate limit.")
        if maximum_preview_bytes_total < 1 or maximum_preview_bytes_total > 25_000_000:
            raise ValueError("Artwork preview budget must be between 1 byte and 25 MB.")
        if not 5.0 <= maximum_search_seconds <= 85.0:
            raise ValueError("Artwork search duration must be between 5 and 85 seconds.")
        if not 1 <= maximum_parallel_sources <= 8:
            raise ValueError("Artwork parallel source limit must be between 1 and 8.")
        self._gateway = gateway
        self._provider_image_clients = dict(provider_image_clients or {})
        if image_client is not None:
            self._provider_image_clients.setdefault("coverartarchive", image_client)
        self._catalog_gateways = catalog_gateways
        self._itunes_collection_gateway = itunes_collection_gateway
        self._fallback_catalog_gateways = fallback_catalog_gateways
        self._contextual_gateways = contextual_gateways
        self._linked_release_gateways = linked_release_gateways
        self._release_group_cover_gateways = release_group_cover_gateways
        self._release_group_gateway = release_group_gateway
        self._album_master_gateways = album_master_gateways
        self._maximum_candidates = maximum_candidates
        self._maximum_candidates_per_source = per_source_limit
        self._maximum_preview_bytes_total = maximum_preview_bytes_total
        self._maximum_search_seconds = maximum_search_seconds
        self._maximum_parallel_sources = maximum_parallel_sources
        self._monotonic = monotonic_clock
        self._artist_aliases_match = artist_aliases_match
        self._mark_another_act = mark_another_act
        self._include_linked_discogs = include_linked_discogs
        self._edition_ranking = edition_ranking
        # 0.7.90 (ruling an, setting artwork_original_country_front): the album's original
        # country's front cover first.
        self._original_country_front = original_country_front
        self._single_release_gateways = single_release_gateways
        self._linked_discogs_for_singles = linked_discogs_for_singles
        # 0.7.87 (settings artwork_candidate_discogs_sources, artwork_a_side_album_search).
        self._candidate_discogs_sources = candidate_discogs_sources
        self._a_side_album = a_side_album
        # 0.7.79 (setting discogs_release_proof_cover): a Discogs proposal's own release images.
        self._discogs_proof_images = discogs_proof_images
        # 0.7.94 (part B, setting artwork_discogs_various_artists_master): a Various Artists
        # album master of the album's own year is the album's.
        self._various_artists_masters = various_artists_masters
        self._lookups_off = lookups_off

    def lookups_off(self, *, fresh: bool = False) -> str | None:
        """Why no cover is looked up now (0.9.10), or None."""

        off = getattr(self, "_lookups_off", None)
        return None if off is None else off(fresh=fresh)

    def _release_countries(self, release_group_id: str, release_id: str | None) -> dict[str, Any]:
        """0.7.90 (ruling an): the countries of the album's official editions and its original
        country (the earliest dated edition's), from one cached release-group browse; nothing
        when the gateway cannot tell (the ranking is then unchanged)."""

        gateway = self._release_group_gateway
        dated = getattr(gateway, "release_group_dated_releases", None)
        if not callable(dated) or release_group_id.startswith(("itunes-", "discogs-")):
            return {}
        try:
            releases = tuple(dated(release_group_id))
        except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
            return {}
        countries = {
            str(item.release_id).casefold(): str(item.country).casefold()
            for item in releases
            if getattr(item, "country", None)
        }
        original = min(
            (item for item in releases if getattr(item, "date", None) and item.country),
            key=lambda item: (str(item.date).ljust(10, "9"), str(item.release_id)),
            default=None,
        )
        if original is None:
            return {}
        return {
            "release_countries": countries,
            "original_country": str(original.country).casefold(),
        }

    def discover(
        self,
        release_id: str | None,
        *,
        artist: str | None = None,
        album: str | None = None,
        title: str | None = None,
        context_id: str | None = None,
        release_group_id: str | None = None,
        source_path: Path | None = None,
        alternate_release_ids: tuple[str, ...] = (),
        is_cancelled: Callable[[], bool] | None = None,
        on_source_outcome: Callable[[ArtworkSourceOutcome], None] | None = None,
        on_candidates_changed: Callable[[tuple[ArtworkCandidate, ...]], None] | None = None,
        load_previews: bool = True,
        release_date: str | None = None,
        original_release_date: str | None = None,
        album_artist: str | None = None,
        reviewer_album: bool = False,
        include_linked_discogs: bool | None = None,
        explicitness: EditionAdvisory | None = None,
        release_types: tuple[str, ...] = (),
        release_country: str | None = None,
        discogs_proof_release: str | None = None,
        candidate_discogs: bool | None = None,
        release_track_total: int | None = None,
    ) -> ArtworkDiscovery:
        """Return bounded candidates and optionally observe sanitized incremental results.

        ``candidate_discogs`` (0.7.87; ``None`` takes the service's default, the setting
        ``artwork_candidate_discogs_sources``): a discovery for a researched candidate also
        asks the Discogs sources a reviewer's album search asks: the linked Discogs releases of
        its releases whatever the cover count, the Discogs album masters of its album (another
        act's left out), and the single-release search for a single, an EP or a release before
        1970. With the service's ``a_side_album`` (setting ``artwork_a_side_album_search``) a
        release titled "A-Side / B-Side" is searched by its A-side too, as an album master and
        as a single (cover-holds-1026: Discogs knew Decca 18699 as "Till the End of Time").

        ``discogs_proof_release`` (0.7.79) is a Discogs proposal's release
        (``discogs-release-<id>`` or ``discogs-master-<id>``): its own primary image is a
        catalog source asked first (``discogs_proof_images``, setting
        ``discogs_release_proof_cover``).

        ``release_country`` (0.7.71) is the candidate release's MusicBrainz country ("US",
        "GB", "XE"): the Discogs single search ranks that country's pressings first.

        ``release_types`` (0.7.70) are the candidate release's MusicBrainz types as research
        stored them (the primary type first). A single, an EP or a release before 1970
        (``single_release_kind``; without types a store's "- Single" title or a release titled
        as the song is a single) always has its linked Discogs releases asked while the setting
        ``artwork_linked_discogs_for_singles`` is on (an explicit ``include_linked_discogs``
        false turns that off for one search), and a single's or an EP's own 7-inch, 10-inch, 45
        and 78 rpm releases are searched on Discogs (``single_release_gateways``). The result
        says why the linked releases were asked (``linked_discogs_reason``). A store image of
        such a release whose design no image of the release itself shows is marked
        ``non_original`` "store_graphic".

        ``include_linked_discogs`` (0.7.65; ``None`` takes the service's default, the setting
        ``artwork_include_linked_discogs``): the Discogs releases the exact MusicBrainz releases
        link (the candidate's release, its known editions and the album group's editions, at
        most three) are always asked for their images, not only when fewer than three covers of
        the act were found. A pre-LP single without a picture sleeve has only a label scan, on
        Discogs; store graphics met the threshold, so the scan was never offered (Billy Bland
        "Let the Little Girl Dance", MusicBrainz 90be3fd7, Discogs 8160036). The lookups go
        through the linked Discogs gateway: its rate limit, cache and token handling.

        ``release_date``/``original_release_date`` of the Review candidate let the ranking tell
        a later reissue of the matched release from the album's original edition (0.7.19).
        ``album_artist`` of the candidate is its act too when a cover's album artist is compared
        without release context (``ArtworkCandidate.another_act``, 0.7.24). With release context
        (a researched candidate), an Apple or Deezer album of another act is not offered at all
        (0.7.31: Toni Basil's "Word of Mouth" was recommended Cowboy Mouth's).

        ``reviewer_album`` (0.7.30): the candidate holds reviewer-supplied values (a
        ``manual-values`` candidate). Without an attached release (no ``release_id`` or
        ``release_group_id``) its album is authoritative, and the providers are searched for that
        album by the album artist (else the artist), the album and its year
        (``find_reviewer_album_editions``): the MusicBrainz album group and the Cover Art Archive
        fronts of its earliest official editions, Apple and Deezer album searches without a
        song-title fallback, the group's representative cover and a Discogs album master when no
        original edition has a front, and Discogs releases linked from the original editions.
        Example: for The Kings' "The Kings Are Here" (1980) only "The Kings Are Here and
        More" CD covers were offered, so the file kept its old compilation cover. 0.7.94
        (part B; for when the MusicBrainz album search is unavailable):
        a catalog that finds nothing for an album with a presenter's prefix is asked for the
        presented title (Deezer's "We Invented The Remix"), an album credited to the act by the
        researched candidate's act comparison is kept (Deezer's "Diddy" for "P. Diddy"), and a
        Discogs master credited to Various Artists of the album's year is the album's
        (``various_artists_masters``).

        0.7.35: a ``plex`` or ``local`` cover whose preview is the ``source_path`` file's own
        embedded front cover (the same bytes, or a difference hash within
        _OWN_COVER_MAX_DHASH_DISTANCE) is not offered, and the source's outcome says so. Plex
        takes an album's poster from its files, so after an album change the "current Plex
        artwork" of the new album was the previous album's cover still embedded in the file.
        The Plex poster is also offered only for a Plex album of the candidate's title whose
        album artist is not another act (``PlexArtworkGateway``, ``album_artist`` passed to a
        contextual gateway that takes it).
        """

        identity = context_id or release_id
        if not identity:
            raise ValueError("Artwork discovery requires an immutable Review context.")
        if (off := self.lookups_off(fresh=True)) is not None:
            raise ValueError(off if off == UNREADABLE else LOOKUPS_OFF)
        # 0.9.10: no path and no e-mail address is an artist, an album or a title.
        artist, album = song_fact(artist), song_fact(album)
        title, album_artist = song_fact(title), song_fact(album_artist)
        if release_id is not None and release_id.startswith(_DISCOGS_PROOF_RELEASE_PREFIXES):
            # 0.7.79: a Discogs proof proposal's release (the desktop and the processing lane
            # pass the candidate's release ID as it is) is no MusicBrainz release: it is never
            # sent to the Cover Art Archive; its own Discogs images are asked instead.
            discogs_proof_release = discogs_proof_release or release_id
            release_id = None
        catalog_gateways: tuple[ArtworkCatalogGateway, ...] = self._catalog_gateways
        proof_images = getattr(self, "_discogs_proof_images", None)
        if discogs_proof_release and proof_images is not None:
            catalog_gateways = (
                _BoundDiscogsProofGateway(proof_images, discogs_proof_release),
                *catalog_gateways,
            )
        # 0.7.69: the edition the candidate names, else its album and title's own qualifiers;
        # without one the candidate release's own archive front decides (or nothing moves).
        advisory = explicitness or explicitness_from_text(album, title)
        linked_discogs_requested = (
            self._include_linked_discogs
            if include_linked_discogs is None
            else bool(include_linked_discogs)
        )
        reviewer_mode = bool(
            reviewer_album
            and release_id is None
            and release_group_id is None
            and album
            and album.strip()
            and ((album_artist or "").strip() or (artist or "").strip())
        )
        # 0.7.87: a researched candidate's discovery asks the Discogs sources too.
        candidate_extra = (
            bool(
                getattr(self, "_candidate_discogs_sources", False)
                if candidate_discogs is None
                else candidate_discogs
            )
            and not reviewer_mode
        )
        # 0.7.91 (the AGREE shortcut): an LP titled after two songs is no single.
        a_side = a_side_search_title(
            album,
            release_types=release_types,
            release_track_total=release_track_total,
            enabled=bool(getattr(self, "_a_side_album", False)),
        )
        # The album artist names the album's act (John Barry's "The Man With the Golden Gun"
        # soundtrack for Lulu's title song); the artist when there is none.
        search_artist = (
            " ".join((album_artist or "").split()) or " ".join((artist or "").split())
            if reviewer_mode
            else artist
        )
        album_year = _year(original_release_date) or _year(release_date)
        # 0.7.70 (roadmap 13): a single, an EP or a release before 1970.
        release_kind: SingleReleaseKind | None = single_release_kind(
            release_types=release_types, album=album, title=title, year=album_year
        )
        ranking_context = ArtworkRankingContext(
            album=album,
            release_id=release_id,
            release_group_id=release_group_id,
            release_date=release_date,
            original_release_date=original_release_date,
            title=title,
            explicitness=advisory,
            edition_ranking=self._edition_ranking,
            release_types=tuple(release_types),
        )
        if self._original_country_front and release_group_id:
            # 0.7.90 (ruling an): each edition's country and the album's original country.
            ranking_context = replace(
                ranking_context, **self._release_countries(release_group_id, release_id)
            )
        # Provider IDs are namespaced. A catalog collection must never be sent as a CAA MBID,
        # including discovery invoked directly by the desktop rather than automation.
        if release_id is not None and release_id.startswith("itunes-collection-"):
            collection_id = itunes_collection_number(release_id)
            if (
                collection_id is None
                or self._itunes_collection_gateway is None
                or not artist
                or not album
            ):
                raise ValueError(
                    "Exact Apple collection artwork requires a valid ID, artist, album "
                    "and lookup gateway."
                )
            # Reuse bounded/cancellable source and preview machinery with only the exact
            # lookup adapter. No CAA, release-group, folder/Plex or broad catalog fallback.
            narrowed = ArtworkDiscoveryService(
                self._gateway,
                None,
                catalog_gateways=(
                    _BoundCollectionGateway(self._itunes_collection_gateway, collection_id),
                ),
                provider_image_clients=self._provider_image_clients,
                maximum_candidates=self._maximum_candidates,
                maximum_candidates_per_source=self._maximum_candidates_per_source,
                maximum_preview_bytes_total=self._maximum_preview_bytes_total,
                maximum_search_seconds=self._maximum_search_seconds,
                maximum_parallel_sources=self._maximum_parallel_sources,
                monotonic_clock=self._monotonic,
                # The collection is the verified album of the candidate itself.
                mark_another_act=False,
                edition_ranking=self._edition_ranking,
            )
            found = narrowed.discover(
                None,
                artist=artist,
                album=album,
                title=title,
                context_id=identity,
                is_cancelled=is_cancelled,
                on_source_outcome=on_source_outcome,
                on_candidates_changed=on_candidates_changed,
                load_previews=load_previews,
                release_date=release_date,
                original_release_date=original_release_date,
                explicitness=advisory,
            )
            return replace(
                found, collection_binding=ArtworkCollectionBinding(release_id, artist, album)
            )
        alternate_release_ids = tuple(
            value
            for value in alternate_release_ids
            if not value.startswith(("itunes-collection-", *_DISCOGS_PROOF_RELEASE_PREFIXES))
        )
        if len(alternate_release_ids) > _MAX_ALBUM_EDITION_LOOKUPS:
            raise ValueError(
                f"Artwork discovery accepts at most {_MAX_ALBUM_EDITION_LOOKUPS} album editions."
            )
        release: CoverArtRelease | None = None
        groups: list[tuple[str, tuple[CoverArtImage, ...]]] = []
        outcomes: list[ArtworkSourceOutcome] = []
        deadline = self._monotonic() + self._maximum_search_seconds
        budget_reported = False

        def record_outcome(outcome: ArtworkSourceOutcome) -> None:
            outcomes.append(outcome)
            if on_source_outcome is not None:
                on_source_outcome(outcome)

        def within_budget() -> bool:
            nonlocal budget_reported
            if self._monotonic() < deadline:
                return True
            if not budget_reported:
                budget_reported = True
                record_outcome(
                    ArtworkSourceOutcome(
                        "Artwork search time budget",
                        "failed",
                        "The bounded interactive search ended and retained every validated result "
                        "already found.",
                    )
                )
            return False

        def deadline_or_cancelled() -> bool:
            return (
                bool(is_cancelled is not None and is_cancelled()) or self._monotonic() >= deadline
            )

        # 0.7.90 (part B): the shared rate limiters take turns by caller: a discovery is batch
        # discovery unless its caller names one (a person's single search is interactive,
        # research's own covers research); the caller's wait observer is kept.
        source_cancelled = tagged_cancellation(
            ObservedCancellation(
                deadline_or_cancelled,
                getattr(is_cancelled, "observer", None),
                caller=getattr(is_cancelled, "limiter_caller", None) or current_limiter_caller(),
            ),
            "discovery",
        )

        has_catalog_cues = bool(artist and (album or title)) or reviewer_mode
        # 0.7.30: the reviewer's album and its original editions, when the album-group gateway
        # can search album titles and read edition dates (a legacy gateway keeps the 0.7.24
        # exact artist+album match below).
        reviewer_gateway = self._release_group_gateway
        reviewer_step = bool(
            reviewer_mode
            and search_artist
            and album
            and reviewer_gateway is not None
            and callable(getattr(reviewer_gateway, "search_album_release_groups", None))
            and callable(getattr(reviewer_gateway, "release_group_dated_releases", None))
        )
        reviewer_editions: ReviewerAlbumEditions | None = None

        def find_editions() -> ReviewerAlbumEditions:
            if reviewer_gateway is None or not search_artist or not album:
                raise ValueError("The reviewer's album search requires an artist and album.")
            return find_reviewer_album_editions(
                reviewer_gateway,
                self._gateway,
                album=album,
                artist=search_artist,
                acts=(artist, album_artist),
                year=album_year,
                aliases_match=self._artist_aliases_match,
                maximum_images=self._maximum_candidates_per_source,
                is_cancelled=source_cancelled,
            )

        # 0.7.24: without MusicBrainz release context, catalogs match the album by its title, so
        # another act's album of the same title can answer (Gabrielle's "Find Your Way" found
        # Acappella's). With release context the ranking is unchanged.
        without_release_context = release_id is None and release_group_id is None
        another_act_verdicts: dict[tuple[str, int, str], bool] = {}
        # 0.7.94 (part B, setting artwork_discogs_various_artists_master): the Various Artists
        # album masters of the album's own year the master search kept as the album's.
        album_various_masters: set[tuple[str, int]] = set()

        def names_another_act(image: CoverArtImage) -> bool:
            if not (self._mark_another_act and without_release_context):
                return False
            if (image.provider_key, image.image_id) in album_various_masters:
                return False
            key = (image.provider_key, image.image_id, image.comment or "")
            if key not in another_act_verdicts:
                # 0.7.94 (part B): only when the researched candidate's act comparison (0.7.31)
                # agrees: Deezer's "Diddy" album is P. Diddy's.
                another_act_verdicts[key] = artwork_names_another_act(
                    image,
                    artist,
                    album=album,
                    album_artist=album_artist,
                    aliases_match=self._artist_aliases_match,
                ) and provider_credit_names_another_act(image, (artist, album_artist))
            return another_act_verdicts[key]

        def same_act_count() -> int:
            return sum(
                1 for _source, images in groups for image in images if not names_another_act(image)
            )

        def store_album_of_another_act(image: CoverArtImage) -> bool:
            """0.7.31: a store's album (Apple, Deezer) of another act, for a researched candidate.

            Example (a cover pre-review): Toni Basil "Mickey", album "Word of Mouth"
            (1981), was recommended Apple 79312483, Cowboy Mouth's "Word of Mouth"; the
            alternates were Jaco Pastorius's and Mike + the Mechanics' albums of that title.
            Apple's search falls back to the album title alone when the act's own album is
            missing from the store. With release context the album is the candidate's own, so
            another act's album of its title is not offered at all. Dropping needs the act
            comparison of the filename-vs-tags rule as well (``tags_name_another_act``): two joint
            credits led by one act ("Puff Daddy & The Family" for "Puff Daddy & Faith Evans"'s
            "No Way Out"), one credit's words inside the other's, or an act's initials are the
            same act.
            """

            if not (
                self._mark_another_act
                and not without_release_context
                and image.provider_key in _DIGITAL_MASTER_PROVIDERS
                and artwork_names_another_act(
                    image,
                    artist,
                    album=album,
                    album_artist=album_artist,
                    aliases_match=self._artist_aliases_match,
                )
            ):
                return False
            provider_artist = artwork_album_artist(image)
            return all(
                tags_name_another_act(provider_artist, act)
                for act in (artist, album_artist)
                if act and act.strip()
            )

        def offered(image: CoverArtImage, thumbnail: ArtworkImageBytes | None) -> ArtworkCandidate:
            return ArtworkCandidate(
                image=image, thumbnail=thumbnail, another_act=names_another_act(image)
            )

        def fetch_exact_release() -> CoverArtRelease:
            if release_id is None:
                raise ValueError("Exact-release artwork work requires a release identifier.")
            _raise_if_cancelled(is_cancelled)
            release_method = self._gateway.release
            result = (
                release_method(release_id, is_cancelled=source_cancelled)
                if _supports_cancellation(release_method)
                else release_method(release_id)
            )
            _raise_if_cancelled(is_cancelled)
            return result

        def search_reviewer_album(
            gateway: ArtworkCatalogGateway, searched_artist: str, searched_album: str
        ) -> tuple[CoverArtImage, ...]:
            # 0.7.30: the reviewer's album only, never a song-title fallback.
            album_method = getattr(gateway, "search_album", None)
            if callable(album_method):
                found: tuple[CoverArtImage, ...] = (
                    album_method(
                        artist=searched_artist,
                        album=searched_album,
                        is_cancelled=source_cancelled,
                    )
                    if _supports_cancellation(album_method)
                    else album_method(artist=searched_artist, album=searched_album)
                )
            else:
                search = gateway.search
                found = (
                    search(
                        artist=searched_artist,
                        album=searched_album,
                        title=None,
                        is_cancelled=source_cancelled,
                    )
                    if _supports_cancellation(search)
                    else search(artist=searched_artist, album=searched_album, title=None)
                )
            _raise_if_cancelled(is_cancelled)
            # Another act's album of the reviewer's title is not offered.
            return tuple(image for image in found if not names_another_act(image))

        def search_catalog(gateway: ArtworkCatalogGateway) -> tuple[CoverArtImage, ...]:
            if artist is None and not reviewer_mode:
                raise ValueError("Catalog artwork work requires an artist.")
            _raise_if_cancelled(is_cancelled)
            if reviewer_mode and search_artist and album:
                kept = search_reviewer_album(gateway, search_artist, album)
                presented = presented_album_title(album)
                if (
                    not kept
                    and presented is not None
                    and album_title_key(presented) != album_title_key(album)
                ):
                    # 0.7.94 (part B): a catalog that knows the album only by the title its
                    # presenter's prefix introduces (Deezer's "We Invented The Remix" for
                    # "P. Diddy & Bad Boy Records Present... We Invented the Remix").
                    kept = search_reviewer_album(gateway, search_artist, presented)
                return kept
            if artist is None:
                raise ValueError("Catalog artwork work requires an artist.")
            search_method = gateway.search
            result = (
                search_method(
                    artist=artist,
                    album=album,
                    title=title,
                    is_cancelled=source_cancelled,
                )
                if _supports_cancellation(search_method)
                else search_method(artist=artist, album=album, title=title)
            )
            _raise_if_cancelled(is_cancelled)
            return tuple(image for image in result if not store_album_of_another_act(image))

        def search_release_group_cover(
            gateway: ArtworkReleaseGroupCoverGateway,
        ) -> tuple[CoverArtImage, ...]:
            if release_group_id is None:
                raise ValueError("Release-group artwork work requires a release-group identifier.")
            _raise_if_cancelled(is_cancelled)
            group_method = gateway.release_group_artwork
            result = (
                group_method(
                    release_group_id,
                    is_cancelled=source_cancelled,
                )
                if _supports_cancellation(group_method)
                else group_method(release_group_id)
            )
            _raise_if_cancelled(is_cancelled)
            return result

        def search_contextual(gateway: ContextualArtworkGateway) -> tuple[CoverArtImage, ...]:
            if source_path is None or artist is None:
                raise ValueError("Contextual artwork work requires a source path and artist.")
            _raise_if_cancelled(is_cancelled)
            context_method = gateway.search_context
            # 0.7.35: the Plex album's artist is compared with the candidate's album artist too.
            optional: dict[str, Any] = (
                {"album_artist": album_artist}
                if _accepts_keyword(context_method, "album_artist")
                else {}
            )
            result = (
                context_method(
                    source_path=source_path,
                    artist=artist,
                    album=album,
                    title=title,
                    is_cancelled=source_cancelled,
                    **optional,
                )
                if _supports_cancellation(context_method)
                else context_method(
                    source_path=source_path,
                    artist=artist,
                    album=album,
                    title=title,
                    **optional,
                )
            )
            _raise_if_cancelled(is_cancelled)
            return result

        catalog_results: list[
            tuple[ArtworkCatalogGateway, tuple[CoverArtImage, ...] | Exception | None]
        ] = []
        group_cover_results: list[
            tuple[ArtworkReleaseGroupCoverGateway, tuple[CoverArtImage, ...] | None]
        ] = []
        contextual_results: list[
            tuple[ContextualArtworkGateway, tuple[CoverArtImage, ...] | None]
        ] = []
        _raise_if_cancelled(is_cancelled)
        first_wave_count = (
            int(release_id is not None)
            + int(reviewer_step)
            + (len(catalog_gateways) if has_catalog_cues else 0)
            + (len(self._release_group_cover_gateways) if release_group_id is not None else 0)
            + (len(self._contextual_gateways) if source_path is not None and artist else 0)
        )
        # Even one network source runs through the cancellable future boundary. This keeps a
        # minimal/custom runtime from blocking selection changes when its only provider ignores
        # cooperative cancellation; production normally has several sources in this wave.
        run_parallel_source_wave = first_wave_count > 0 and within_budget()
        if run_parallel_source_wave:
            # Exact release, release group, and independent catalogs do not depend on one another.
            # Execute the bounded network calls together, then publish their results in stable
            # source order so ranking, history, and UI rendering remain deterministic.
            executor = ThreadPoolExecutor(
                max_workers=min(
                    self._maximum_parallel_sources,
                    first_wave_count,
                ),
                thread_name_prefix="artwork-source",
            )
            source_futures: tuple[Future[Any], ...] = ()
            abandoned_source_futures = False
            try:
                exact_future: Future[CoverArtRelease] | None = (
                    executor.submit(fetch_exact_release) if release_id is not None else None
                )
                editions_future: Future[ReviewerAlbumEditions] | None = (
                    executor.submit(find_editions) if reviewer_step else None
                )
                catalog_futures = tuple(
                    (gateway, executor.submit(search_catalog, gateway))
                    for gateway in catalog_gateways
                    if has_catalog_cues
                )
                group_cover_futures = tuple(
                    (gateway, executor.submit(search_release_group_cover, gateway))
                    for gateway in self._release_group_cover_gateways
                    if release_group_id is not None
                )
                contextual_futures = tuple(
                    (gateway, executor.submit(search_contextual, gateway))
                    for gateway in self._contextual_gateways
                    if source_path is not None and artist
                )
                source_futures = tuple(
                    source_future
                    for source_future in (
                        exact_future,
                        editions_future,
                        *(future for _gateway, future in catalog_futures),
                        *(future for _gateway, future in group_cover_futures),
                        *(future for _gateway, future in contextual_futures),
                    )
                    if source_future is not None
                )
                source_pending = set(source_futures)
                # Never wait indefinitely for a provider that ignored cooperative cancellation.
                # A selection change must retire this worker promptly so the next track can use
                # artwork search. Network transports retain their own finite request timeout and
                # are allowed to finish in the detached pool after their result is discarded.
                while source_pending and not source_cancelled():
                    source_completed, _remaining = wait(
                        source_pending,
                        timeout=0.10,
                        return_when=FIRST_COMPLETED,
                    )
                    source_pending.difference_update(source_completed)
                abandoned_source_futures = bool(source_pending)
                if abandoned_source_futures:
                    for pending_future in source_pending:
                        pending_future.cancel()
                _raise_if_cancelled(is_cancelled)

                if (
                    exact_future is not None
                    and exact_future.done()
                    and not exact_future.cancelled()
                ):
                    try:
                        release = exact_future.result()
                    except (OSError, RuntimeError, ValueError):
                        if not (artist and (album or title) and catalog_gateways):
                            raise
                        record_outcome(
                            ArtworkSourceOutcome(
                                "Cover Art Archive",
                                "failed",
                                "Exact-release source was unavailable.",
                            )
                        )
                    else:
                        images = tuple(
                            replace(image, provider_url=release.provenance_url)
                            for image in release.ranked_images[
                                : self._maximum_candidates_per_source
                            ]
                        )
                        groups.append(("Cover Art Archive", images))
                        record_outcome(
                            ArtworkSourceOutcome(
                                "Cover Art Archive",
                                "succeeded" if images else "no_match",
                                "Exact-release lookup completed.",
                            )
                        )
                if (
                    editions_future is not None
                    and editions_future.done()
                    and not editions_future.cancelled()
                ):
                    try:
                        reviewer_editions = editions_future.result()
                    except (OSError, RuntimeError, ValueError):
                        reviewer_editions = None
                for catalog_gateway, future in catalog_futures:
                    if not future.done() or future.cancelled():
                        catalog_results.append((catalog_gateway, None))
                        continue
                    try:
                        catalog_results.append((catalog_gateway, future.result()))
                    except (OSError, RuntimeError, ValueError) as error:
                        catalog_results.append((catalog_gateway, error))
                for group_cover_gateway, future in group_cover_futures:
                    if not future.done() or future.cancelled():
                        group_cover_results.append((group_cover_gateway, None))
                        continue
                    try:
                        group_cover_results.append((group_cover_gateway, future.result()))
                    except (OSError, RuntimeError, ValueError):
                        group_cover_results.append((group_cover_gateway, None))
                for contextual_gateway, future in contextual_futures:
                    if not future.done() or future.cancelled():
                        contextual_results.append((contextual_gateway, None))
                        continue
                    try:
                        contextual_results.append((contextual_gateway, future.result()))
                    except (OSError, RuntimeError, ValueError):
                        contextual_results.append((contextual_gateway, None))
            finally:
                executor.shutdown(
                    wait=not abandoned_source_futures,
                    cancel_futures=abandoned_source_futures,
                )
            _raise_if_cancelled(is_cancelled)
        elif release_id is not None and within_budget():
            try:
                release = fetch_exact_release()
            except (OSError, RuntimeError, ValueError):
                if not (artist and (album or title) and catalog_gateways):
                    raise
                record_outcome(
                    ArtworkSourceOutcome(
                        "Cover Art Archive", "failed", "Exact-release source was unavailable."
                    )
                )
            else:
                images = tuple(
                    replace(image, provider_url=release.provenance_url)
                    for image in release.ranked_images[: self._maximum_candidates_per_source]
                )
                groups.append(("Cover Art Archive", images))
                record_outcome(
                    ArtworkSourceOutcome(
                        "Cover Art Archive",
                        "succeeded" if images else "no_match",
                        "Exact-release lookup completed.",
                    )
                )
        sibling_ids = tuple(
            dict.fromkeys(value for value in alternate_release_ids if value and value != release_id)
        )
        group_release_ids: tuple[str, ...] = ()
        matched_release_group_ids: tuple[str, ...] = ()
        if reviewer_step:
            # 0.7.30: the reviewer's MusicBrainz album and its earliest official editions' fronts
            # come first; their dates make an original edition outrank a later reissue.
            editions = reviewer_editions or ReviewerAlbumEditions(
                failed=True,
                summary=(
                    "The MusicBrainz album search was unavailable or reached the shared search "
                    "deadline."
                ),
            )
            clean_album_front = editions.album_group and any(
                not _contamination_penalty(image, comments=self._edition_ranking)
                for image in editions.images
            )
            masters_found = False
            if not clean_album_front:
                # No clean front of an Album group's original edition: the group's
                # representative front and the album masters (Discogs) are asked too.
                masters_found = self._reviewer_album_fallbacks(
                    groups,
                    editions,
                    artist=search_artist or "",
                    album=album or "",
                    a_side=a_side,
                    year=album_year,
                    within_budget=within_budget,
                    record_outcome=record_outcome,
                    is_cancelled=is_cancelled,
                    source_cancelled=source_cancelled,
                    offered=lambda image: not names_another_act(image),
                    various_masters=album_various_masters,
                )
            if masters_found and editions.release_group_ids and not editions.album_group:
                # The reviewer named an album, MusicBrainz has only a single of that title and
                # Discogs an album master: the single's covers are not the album's (the Hollies'
                # 1969 "He Ain't Heavy, He's My Brother" LP, not the UK single's label).
                editions = replace(
                    editions,
                    images=(),
                    original_release_ids=(),
                    summary=(
                        f"{editions.summary} It is a single of the album's title; an album "
                        "master was offered instead."
                    )[:500],
                )
            record_outcome(
                ArtworkSourceOutcome(
                    "MusicBrainz reviewer album",
                    (
                        "succeeded"
                        if editions.images
                        else "failed"
                        if editions.failed
                        else "no_match"
                    ),
                    editions.summary,
                )
            )
            if editions.images:
                groups.insert(
                    0,
                    (
                        "MusicBrainz original edition covers",
                        editions.images[: self._maximum_candidates_per_source],
                    ),
                )
            group_release_ids = editions.original_release_ids
            ranking_context = replace(
                ranking_context, original_release_ids=editions.original_release_ids
            )
            if editions.album_group and release_kind in {"single", "ep"}:
                # 0.7.70: the reviewer's album is a MusicBrainz Album group, however it is
                # titled (an LP named after its hit): not a single's release.
                release_kind = (
                    "pre_1970"
                    if album_year is not None and album_year <= PRE_LP_LAST_YEAR
                    else None
                )

        def discover_known_siblings() -> None:
            sibling_images: list[CoverArtImage] = []
            sibling_failed = False
            for sibling_id in sibling_ids:
                if not within_budget():
                    break
                try:
                    _raise_if_cancelled(is_cancelled)
                    release_method = self._gateway.release
                    sibling = (
                        release_method(sibling_id, is_cancelled=source_cancelled)
                        if _supports_cancellation(release_method)
                        else release_method(sibling_id)
                    )
                    _raise_if_cancelled(is_cancelled)
                except (OSError, RuntimeError, ValueError):
                    sibling_failed = True
                    continue
                sibling_images.extend(
                    replace(image, provider_url=sibling.provenance_url)
                    for image in sibling.ranked_images[: self._maximum_candidates_per_source]
                )
                if len(sibling_images) >= self._maximum_candidates_per_source:
                    break
            bounded_siblings = tuple(sibling_images[: self._maximum_candidates_per_source])
            groups.append(("Cover Art Archive album editions", bounded_siblings))
            record_outcome(
                ArtworkSourceOutcome(
                    "Cover Art Archive album editions",
                    "succeeded" if bounded_siblings else "failed" if sibling_failed else "no_match",
                    "Known editions from the same MusicBrainz album were checked.",
                )
            )

        if sibling_ids and not has_catalog_cues:
            discover_known_siblings()
        if run_parallel_source_wave:
            for catalog_gateway, answer in catalog_results:
                if not isinstance(answer, tuple):
                    record_outcome(
                        ArtworkSourceOutcome.of_failure(
                            catalog_gateway.provider_name,
                            answer,
                            "Catalog source was unavailable.",
                        )
                    )
                    continue
                images = answer[: self._maximum_candidates_per_source]
                groups.append((catalog_gateway.provider_name, images))
                record_outcome(
                    ArtworkSourceOutcome(
                        catalog_gateway.provider_name,
                        "succeeded" if images else "no_match",
                        "Catalog lookup completed with exact artist/album matching and a bounded "
                        "album/project fallback when needed.",
                    )
                )
        elif artist and (album or title):
            for catalog_gateway in catalog_gateways:
                if not within_budget():
                    break
                try:
                    images = search_catalog(catalog_gateway)
                except (OSError, RuntimeError, ValueError) as error:
                    record_outcome(
                        ArtworkSourceOutcome.of_failure(
                            catalog_gateway.provider_name,
                            error,
                            "Catalog source was unavailable.",
                        )
                    )
                    continue
                images = images[: self._maximum_candidates_per_source]
                groups.append((catalog_gateway.provider_name, images))
                record_outcome(
                    ArtworkSourceOutcome(
                        catalog_gateway.provider_name,
                        "succeeded" if images else "no_match",
                        "Catalog lookup completed with exact artist/album matching and a bounded "
                        "album/project fallback when needed.",
                    )
                )
        if run_parallel_source_wave:
            for group_cover_gateway, result in group_cover_results:
                images = () if result is None else result[: self._maximum_candidates_per_source]
                if result is not None:
                    groups.append((group_cover_gateway.provider_name, images))
                record_outcome(
                    ArtworkSourceOutcome(
                        group_cover_gateway.provider_name,
                        "failed" if result is None else "succeeded" if images else "no_match",
                        "The representative cover for the exact MusicBrainz album group was "
                        "checked directly.",
                    )
                )
        elif release_group_id is not None:
            for group_cover_gateway in self._release_group_cover_gateways:
                if not within_budget():
                    break
                try:
                    images = search_release_group_cover(group_cover_gateway)[
                        : self._maximum_candidates_per_source
                    ]
                except (OSError, RuntimeError, ValueError):
                    record_outcome(
                        ArtworkSourceOutcome(
                            group_cover_gateway.provider_name,
                            "failed",
                            "Release-group artwork source was unavailable.",
                        )
                    )
                    continue
                groups.append((group_cover_gateway.provider_name, images))
                record_outcome(
                    ArtworkSourceOutcome(
                        group_cover_gateway.provider_name,
                        "succeeded" if images else "no_match",
                        "The representative cover for the exact MusicBrainz album group was "
                        "checked directly.",
                    )
                )
        if run_parallel_source_wave:
            for contextual_gateway, result in contextual_results:
                images = () if result is None else result[: self._maximum_candidates_per_source]
                if result is not None:
                    groups.append((contextual_gateway.provider_name, images))
                record_outcome(
                    ArtworkSourceOutcome(
                        contextual_gateway.provider_name,
                        "failed" if result is None else "succeeded" if images else "no_match",
                        "The selected track folder and exact-album sibling tracks were checked.",
                    )
                )
        elif source_path is not None and artist:
            for contextual_gateway in self._contextual_gateways:
                try:
                    images = search_contextual(contextual_gateway)[
                        : self._maximum_candidates_per_source
                    ]
                except (OSError, RuntimeError, ValueError):
                    record_outcome(
                        ArtworkSourceOutcome(
                            contextual_gateway.provider_name,
                            "failed",
                            "Local album artwork lookup was unavailable.",
                        )
                    )
                    continue
                groups.append((contextual_gateway.provider_name, images))
                record_outcome(
                    ArtworkSourceOutcome(
                        contextual_gateway.provider_name,
                        "succeeded" if images else "no_match",
                        "The selected track folder and exact-album sibling tracks were checked.",
                    )
                )
        if sibling_ids and has_catalog_cues and not any(images for _source, images in groups):
            discover_known_siblings()
        # Another act's cover does not count: the album match below then looks for the act's
        # own MusicBrainz album of that title (0.7.24).
        standard_image_count = same_act_count()
        if (
            standard_image_count < _MIN_STRUCTURED_ARTWORK_CHOICES
            and release_group_id is None
            and not reviewer_step
            and search_artist
            and album
            and self._release_group_gateway is not None
            and within_budget()
        ):
            album_match_failed = False
            try:
                _raise_if_cancelled(is_cancelled)
                search_group_method = self._release_group_gateway.search_release_group_ids
                matched_release_group_ids = (
                    search_group_method(
                        artist=search_artist,
                        album=album,
                        limit=3,
                        is_cancelled=source_cancelled,
                    )
                    if _supports_cancellation(search_group_method)
                    else search_group_method(
                        artist=search_artist,
                        album=album,
                        limit=3,
                    )
                )
                _raise_if_cancelled(is_cancelled)
            except (OSError, RuntimeError, ValueError):
                matched_release_group_ids = ()
                album_match_failed = True
            record_outcome(
                ArtworkSourceOutcome(
                    "MusicBrainz album match",
                    (
                        "succeeded"
                        if matched_release_group_ids
                        else "failed"
                        if album_match_failed
                        else "no_match"
                    ),
                    "Exact artist and album cues were checked for a non-collection album identity.",
                )
            )
        release_group_ids = (
            (release_group_id,) if release_group_id is not None else matched_release_group_ids
        )
        if (
            standard_image_count < _MIN_STRUCTURED_ARTWORK_CHOICES
            and release_group_ids
            and self._release_group_gateway is not None
        ):
            deep_images: list[CoverArtImage] = []
            deep_failed = False
            resolved_release_ids: list[str] = []
            for matched_group_id in release_group_ids:
                if not within_budget():
                    break
                try:
                    _raise_if_cancelled(is_cancelled)
                    release_ids_method = self._release_group_gateway.release_ids
                    matched_release_ids = (
                        release_ids_method(
                            matched_group_id,
                            limit=_MAX_ALBUM_EDITION_LOOKUPS,
                            is_cancelled=source_cancelled,
                        )
                        if _supports_cancellation(release_ids_method)
                        else release_ids_method(
                            matched_group_id,
                            limit=_MAX_ALBUM_EDITION_LOOKUPS,
                        )
                    )
                    _raise_if_cancelled(is_cancelled)
                except (OSError, RuntimeError, ValueError):
                    deep_failed = True
                    continue
                for matched_release_id in matched_release_ids:
                    if matched_release_id not in resolved_release_ids:
                        resolved_release_ids.append(matched_release_id)
                    if len(resolved_release_ids) >= _MAX_ALBUM_EDITION_LOOKUPS:
                        break
                if len(resolved_release_ids) >= _MAX_ALBUM_EDITION_LOOKUPS:
                    break
            group_release_ids = tuple(resolved_release_ids)
            already_checked = {release_id, *sibling_ids}
            for group_release_id in group_release_ids:
                if not within_budget():
                    break
                if group_release_id in already_checked:
                    continue
                already_checked.add(group_release_id)
                try:
                    _raise_if_cancelled(is_cancelled)
                    release_method = self._gateway.release
                    edition = (
                        release_method(group_release_id, is_cancelled=source_cancelled)
                        if _supports_cancellation(release_method)
                        else release_method(group_release_id)
                    )
                    _raise_if_cancelled(is_cancelled)
                except (OSError, RuntimeError, ValueError):
                    deep_failed = True
                    continue
                deep_images.extend(
                    replace(image, provider_url=edition.provenance_url)
                    for image in edition.ranked_images[: self._maximum_candidates_per_source]
                )
                if len(deep_images) >= self._maximum_candidates_per_source:
                    break
            bounded_deep = tuple(deep_images[: self._maximum_candidates_per_source])
            groups.append(("MusicBrainz release-group covers", bounded_deep))
            record_outcome(
                ArtworkSourceOutcome(
                    "MusicBrainz release-group covers",
                    "succeeded" if bounded_deep else "failed" if deep_failed else "no_match",
                    "Deep search checked other known editions from the original album group.",
                )
            )
        structured_image_count = same_act_count()
        # 0.7.70 (roadmap 13, setting artwork_linked_discogs_for_singles): a single, an EP or a
        # release before 1970 always asks its linked Discogs releases (a pre-LP single's label
        # or sleeve), unless this search was explicitly told not to.
        linked_for_kind = bool(
            include_linked_discogs is None
            and self._linked_discogs_for_singles
            and release_kind is not None
        )
        # 0.7.87: a researched candidate asks them whatever the cover count, unless this search
        # was explicitly told not to.
        linked_for_candidate = candidate_extra and include_linked_discogs is not False
        linked_discogs_reason: str | None = None
        if (
            structured_image_count < _MIN_STRUCTURED_ARTWORK_CHOICES
            or linked_discogs_requested
            or linked_for_kind
            or linked_for_candidate
        ) and self._linked_release_gateways:
            linked_release_ids = tuple(
                dict.fromkeys(
                    value for value in (release_id, *sibling_ids, *group_release_ids) if value
                )
            )[:_MAX_LINKED_RELEASE_LOOKUPS]
            if linked_release_ids:
                linked_discogs_reason = (
                    "requested"
                    if linked_discogs_requested
                    else release_kind
                    if linked_for_kind
                    else "candidate_discogs"
                    if linked_for_candidate
                    and structured_image_count >= _MIN_STRUCTURED_ARTWORK_CHOICES
                    else "few_covers"
                )
            for linked_gateway in self._linked_release_gateways:
                if not within_budget():
                    break
                linked_images: list[CoverArtImage] = []
                linked_failed = False
                for linked_release_id in linked_release_ids:
                    if not within_budget():
                        break
                    try:
                        _raise_if_cancelled(is_cancelled)
                        linked_method = linked_gateway.release_artwork
                        images = (
                            linked_method(
                                linked_release_id,
                                is_cancelled=source_cancelled,
                            )
                            if _supports_cancellation(linked_method)
                            else linked_method(linked_release_id)
                        )
                        _raise_if_cancelled(is_cancelled)
                    except (OSError, RuntimeError, ValueError):
                        linked_failed = True
                        continue
                    linked_images.extend(images[: self._maximum_candidates_per_source])
                    if len(linked_images) >= self._maximum_candidates_per_source:
                        break
                bounded_linked = tuple(linked_images[: self._maximum_candidates_per_source])
                groups.append((linked_gateway.provider_name, bounded_linked))
                record_outcome(
                    ArtworkSourceOutcome(
                        linked_gateway.provider_name,
                        (
                            "succeeded"
                            if bounded_linked
                            else "failed"
                            if linked_failed
                            else "no_match"
                        ),
                        "Exact MusicBrainz release links were checked for a Discogs cover"
                        + (
                            " (requested: include_linked_discogs)."
                            if linked_discogs_requested
                            and structured_image_count >= _MIN_STRUCTURED_ARTWORK_CHOICES
                            else (
                                f" ({_RELEASE_KIND_LABELS[release_kind]} under Linked "
                                f"Discogs for singles)."
                            )
                            if linked_for_kind
                            and release_kind is not None
                            and structured_image_count >= _MIN_STRUCTURED_ARTWORK_CHOICES
                            else " (from Candidate covers: Discogs sources)."
                            if linked_for_candidate
                            and structured_image_count >= _MIN_STRUCTURED_ARTWORK_CHOICES
                            else "."
                        ),
                    )
                )
        # 0.7.70 (roadmap 13, setting artwork_discogs_single_search): a single's or an EP's own
        # 7-inch, 10-inch, 45 and 78 rpm releases, by artist and song title; another act's
        # single of the same song is not offered.
        single_title = " ".join((title or album or "").split())
        single_artist = " ".join((search_artist or artist or "").split())
        # 0.7.87: a release titled "A / B" is a single's title (searched by its A-side too); a
        # researched candidate's release before 1970 is searched as a single as well (a 78 is
        # often catalogued as an album).
        single_titles = tuple(
            dict.fromkeys(
                value for value in (single_title, " ".join((a_side or "").split())) if value
            )
        )
        searched_as_single = (
            release_kind in {"single", "ep"}
            or a_side is not None
            or (candidate_extra and release_kind == "pre_1970")
        )
        if self._single_release_gateways and searched_as_single and single_titles and single_artist:
            for single_gateway in self._single_release_gateways:
                if not within_budget():
                    break
                try:
                    _raise_if_cancelled(is_cancelled)
                    single_method = single_gateway.search_single
                    # 0.7.71: the release's country and kind, to a gateway that takes them.
                    single_options: dict[str, Any] = {}
                    if _accepts_keyword(single_method, "country"):
                        single_options["country"] = release_country
                    if _accepts_keyword(single_method, "kind"):
                        single_options["kind"] = (
                            release_kind if release_kind in {"single", "ep"} else "single"
                        )
                    if _supports_cancellation(single_method):
                        single_options["is_cancelled"] = source_cancelled
                    found_singles: list[CoverArtImage] = []
                    for searched_title in single_titles:
                        if not within_budget():
                            break
                        found_singles.extend(
                            single_method(
                                artist=single_artist,
                                title=searched_title,
                                year=album_year,
                                **single_options,
                            )
                        )
                        _raise_if_cancelled(is_cancelled)
                except (OSError, RuntimeError, ValueError):
                    record_outcome(
                        ArtworkSourceOutcome(
                            single_gateway.provider_name,
                            "failed",
                            "The single-release search was unavailable.",
                        )
                    )
                    continue
                single_images = tuple(
                    image
                    for image in found_singles
                    if not artwork_names_another_act(
                        image,
                        artist,
                        album=album,
                        album_artist=album_artist,
                        aliases_match=self._artist_aliases_match,
                    )
                )[: self._maximum_candidates_per_source]
                groups.append((single_gateway.provider_name, single_images))
                record_outcome(
                    ArtworkSourceOutcome(
                        single_gateway.provider_name,
                        "succeeded" if single_images else "no_match",
                        "The single's 7-inch, 10-inch, 45 and 78 rpm releases were searched by "
                        "artist and song title"
                        + (
                            f' and by the A-side title "{a_side}".'
                            if a_side is not None and len(single_titles) > 1
                            else "."
                        ),
                    )
                )
        # 0.7.87: a researched candidate's album is searched as a Discogs album master too, by
        # its title and its A-side, another act's master left out (the BluesWay LP front of
        # "I Couldn't Believe My Eyes" was only on its Discogs master).
        if candidate_extra and self._album_master_gateways and album and album.strip():
            master_artist = " ".join((album_artist or "").split()) or single_artist
            self._candidate_album_masters(
                groups,
                artist=master_artist,
                albums=tuple(
                    dict.fromkeys(
                        value
                        for value in (" ".join(album.split()), " ".join((a_side or "").split()))
                        if value
                    )
                ),
                year=album_year,
                within_budget=within_budget,
                record_outcome=record_outcome,
                is_cancelled=is_cancelled,
                source_cancelled=source_cancelled,
                offered=lambda image: (
                    not artwork_names_another_act(
                        image,
                        artist,
                        album=album,
                        album_artist=album_artist,
                        aliases_match=self._artist_aliases_match,
                    )
                ),
                various_masters=album_various_masters,
            )
        any_images_found = any(images for _source, images in groups)
        if not any_images_found and self._fallback_catalog_gateways:
            for fallback_gateway in self._fallback_catalog_gateways:
                if not within_budget():
                    break
                try:
                    images = search_catalog(fallback_gateway)[: self._maximum_candidates_per_source]
                except (OSError, RuntimeError, ValueError):
                    record_outcome(
                        ArtworkSourceOutcome(
                            fallback_gateway.provider_name,
                            "failed",
                            "The guarded broad-image fallback was unavailable or reached the "
                            "shared search deadline.",
                        )
                    )
                    continue
                groups.append((fallback_gateway.provider_name, images))
                record_outcome(
                    ArtworkSourceOutcome(
                        fallback_gateway.provider_name,
                        "succeeded" if images else "no_match",
                        "Strict SafeSearch and artist/album/square-image filters completed; "
                        "retained results require manual review by default.",
                    )
                )
        selected_images = _bounded_source_aware_images(groups, self._maximum_candidates)
        candidates: list[ArtworkCandidate] = []
        preview_failures: dict[str, int] = {}
        # 0.7.35: a Plex poster or local image that is the file's own embedded cover.
        own_cover_omitted: dict[str, int] = {}
        own_cover: list[_EmbeddedCoverIdentity | None] = []

        def is_own_cover(image: CoverArtImage, thumbnail: ArtworkImageBytes) -> bool:
            """Plex and the folder show a file's embedded cover; it is no proof of the album's.

            Example: after Full Auto changed Perry Como "O Holy Night" from "The
            Time-Life Treasury of Christmas" to "Season's Greetings From Perry Como" (no safe
            cover, so the file kept the compilation's), Plex filed the file under the new album
            and took its embedded cover as that album's poster. Discovery offered only that
            poster, and embedding it put the compilation's cover back (Darlene Love "Christmas
            (Baby Please Come Home)" alike, "Absolute Christmas"). Embedding the file's own
            cover changes nothing, and after an album change it is the previous album's.
            """

            if image.provider_key not in _CONTEXTUAL_ARTWORK_PROVIDERS or source_path is None:
                return False
            if not own_cover:
                own_cover.append(_embedded_cover_identity(source_path))
            identity = own_cover[0]
            return identity is not None and identity.matches(thumbnail.data)

        def fetch_preview(image: CoverArtImage, maximum_bytes: int) -> ArtworkImageBytes | None:
            image_client = self._provider_image_clients.get(image.provider_key)
            if image_client is None:
                return None
            for preview_url in _candidate_preview_urls(image):
                if source_cancelled():
                    return None
                try:
                    fetch_method = image_client.fetch
                    result = (
                        fetch_method(
                            preview_url,
                            maximum_bytes=maximum_bytes,
                            is_cancelled=source_cancelled,
                        )
                        if _supports_cancellation(fetch_method)
                        else fetch_method(preview_url, maximum_bytes=maximum_bytes)
                    )
                    _raise_if_cancelled(is_cancelled)
                except ArtworkDiscoveryCancelled:
                    raise
                except (OSError, RuntimeError, ValueError):
                    continue
                return result
            return None

        if not load_previews:
            candidates = [offered(image, None) for image in selected_images]
        else:
            immediate = [
                image
                for image in selected_images
                if image.provider_key not in self._provider_image_clients
            ]
            candidates.extend(offered(image, None) for image in immediate)
            if immediate and on_candidates_changed is not None:
                on_candidates_changed(
                    tuple(
                        rank_with_cross_provider_consensus(
                            candidates, ranking_context, agreement={}, design_hashes={}
                        )
                    )
                )
            queued = [
                (position, image)
                for position, image in enumerate(selected_images)
                if image.provider_key in self._provider_image_clients
            ]
            preview_bytes_available = self._maximum_preview_bytes_total
            next_preview = 0
            in_flight: dict[Future[ArtworkImageBytes | None], tuple[int, CoverArtImage, int]] = {}

            def submit_previews(executor: ThreadPoolExecutor) -> None:
                nonlocal next_preview, preview_bytes_available
                while (
                    next_preview < len(queued)
                    and len(in_flight) < self._maximum_parallel_sources
                    and preview_bytes_available > 0
                    and not source_cancelled()
                ):
                    position, image = queued[next_preview]
                    next_preview += 1
                    reservation = min(_MAX_THUMBNAIL_BYTES, preview_bytes_available)
                    preview_bytes_available -= reservation
                    # 0.7.97 part B: counted on the discovery's thread.
                    phase_timing.count("preview_downloads")
                    in_flight[executor.submit(fetch_preview, image, reservation)] = (
                        position,
                        image,
                        reservation,
                    )

            if queued and within_budget():
                preview_executor = ThreadPoolExecutor(
                    max_workers=min(self._maximum_parallel_sources, len(queued)),
                    thread_name_prefix="artwork-preview",
                )
                abandoned_preview_futures = False
                try:
                    submit_previews(preview_executor)
                    while in_flight:
                        if source_cancelled():
                            abandoned_preview_futures = True
                            for preview_future in in_flight:
                                preview_future.cancel()
                            break
                        preview_completed, _pending = wait(
                            tuple(in_flight),
                            timeout=0.10,
                            return_when=FIRST_COMPLETED,
                        )
                        if not preview_completed:
                            continue
                        for preview_future in sorted(
                            preview_completed, key=lambda item: in_flight[item][0]
                        ):
                            _position, image, reservation = in_flight.pop(preview_future)
                            try:
                                thumbnail = preview_future.result()
                            except ArtworkDiscoveryCancelled:
                                raise
                            except (OSError, RuntimeError, ValueError):
                                thumbnail = None
                            if thumbnail is None:
                                preview_bytes_available += reservation
                                preview_failures[image.provider_name] = (
                                    preview_failures.get(image.provider_name, 0) + 1
                                )
                                continue
                            preview_bytes_available += reservation - len(thumbnail.data)
                            if is_own_cover(image, thumbnail):
                                own_cover_omitted[image.provider_name] = (
                                    own_cover_omitted.get(image.provider_name, 0) + 1
                                )
                                continue
                            candidates.append(offered(image, thumbnail))
                            if on_candidates_changed is not None:
                                on_candidates_changed(
                                    tuple(
                                        rank_with_cross_provider_consensus(
                                            candidates,
                                            ranking_context,
                                            agreement={},
                                            design_hashes={},
                                        )
                                    )
                                )
                        submit_previews(preview_executor)
                finally:
                    preview_executor.shutdown(
                        wait=not abandoned_preview_futures,
                        cancel_futures=abandoned_preview_futures,
                    )
            if source_cancelled() and not (is_cancelled is not None and is_cancelled()):
                within_budget()
        for provider_name, failure_count in preview_failures.items():
            record_outcome(
                ArtworkSourceOutcome(
                    f"{provider_name} preview validation",
                    "failed",
                    f"{failure_count} candidate(s) were omitted because no safe image rendition "
                    "could be downloaded and decoded.",
                )
            )
        for provider_name, omitted_count in own_cover_omitted.items():
            record_outcome(
                ArtworkSourceOutcome(
                    f"{provider_name} own cover",
                    "no_match",
                    f"{omitted_count} candidate(s) were omitted because they are the file's own "
                    "embedded cover; Plex and the folder show a file's cover, which is no proof "
                    "of the candidate album's.",
                )
            )
        _raise_if_cancelled(is_cancelled)
        candidates[:] = rank_with_cross_provider_consensus(candidates, ranking_context)
        # 0.7.70: a store graphic of a single, EP or release before 1970 is marked.
        candidates[:] = mark_store_graphics(candidates, ranking_context)
        return ArtworkDiscovery(
            release=release,
            candidates=tuple(candidates),
            context_id=identity,
            sources=tuple(outcome.source for outcome in outcomes),
            source_outcomes=tuple(outcomes),
            linked_discogs_reason=linked_discogs_reason,
        )

    def _reviewer_album_fallbacks(
        self,
        groups: list[tuple[str, tuple[CoverArtImage, ...]]],
        editions: ReviewerAlbumEditions,
        *,
        artist: str,
        album: str,
        year: int | None,
        within_budget: Callable[[], bool],
        record_outcome: Callable[[ArtworkSourceOutcome], None],
        is_cancelled: Callable[[], bool] | None,
        source_cancelled: Callable[[], bool],
        offered: Callable[[CoverArtImage], bool],
        a_side: str | None = None,
        various_masters: set[tuple[str, int]] | None = None,
    ) -> bool:
        """Covers for a reviewer's album without a clean front of an Album group's original
        edition (0.7.30). 0.7.87: the album masters are searched by the A-side of an "A / B"
        album too (``a_side``). 0.7.94: ``various_masters`` collects the Various Artists masters
        of the album's year kept as the album's (``_candidate_album_masters``).

        The matched MusicBrainz Album group's representative front (Cover Art Archive,
        Fanart.tv), then the album masters (Discogs) found by the album artist, album and year
        that ``offered`` keeps (not another act's). Returns whether an album master was offered.
        """

        limit = self._maximum_candidates_per_source
        masters_found = False
        # A single's representative is the single's cover, which its editions already offered.
        if editions.release_group_ids and editions.album_group:
            group_id = editions.release_group_ids[0]
            for group_gateway in self._release_group_cover_gateways:
                if not within_budget():
                    return masters_found
                try:
                    _raise_if_cancelled(is_cancelled)
                    group_method = group_gateway.release_group_artwork
                    images = tuple(
                        image
                        for image in (
                            group_method(group_id, is_cancelled=source_cancelled)
                            if _supports_cancellation(group_method)
                            else group_method(group_id)
                        )
                        if is_front_cover(image)
                    )[:limit]
                    _raise_if_cancelled(is_cancelled)
                except (OSError, RuntimeError, ValueError):
                    record_outcome(
                        ArtworkSourceOutcome(
                            group_gateway.provider_name,
                            "failed",
                            "Release-group artwork source was unavailable.",
                        )
                    )
                    continue
                groups.append((group_gateway.provider_name, images))
                record_outcome(
                    ArtworkSourceOutcome(
                        group_gateway.provider_name,
                        "succeeded" if images else "no_match",
                        "The representative cover of the reviewer's MusicBrainz album was checked.",
                    )
                )
        masters = self._candidate_album_masters(
            groups,
            artist=artist,
            albums=tuple(dict.fromkeys(value for value in (album, a_side) if value)),
            year=year,
            within_budget=within_budget,
            record_outcome=record_outcome,
            is_cancelled=is_cancelled,
            source_cancelled=source_cancelled,
            offered=offered,
            summary="Album masters of the reviewer's album were searched by artist and title",
            various_masters=various_masters,
        )
        return masters_found or masters

    def _candidate_album_masters(
        self,
        groups: list[tuple[str, tuple[CoverArtImage, ...]]],
        *,
        artist: str,
        albums: tuple[str, ...],
        year: int | None,
        within_budget: Callable[[], bool],
        record_outcome: Callable[[ArtworkSourceOutcome], None],
        is_cancelled: Callable[[], bool] | None,
        source_cancelled: Callable[[], bool],
        offered: Callable[[CoverArtImage], bool],
        summary: str = (
            "Candidate covers: Discogs sources searched for album masters by artist and title"
        ),
        various_masters: set[tuple[str, int]] | None = None,
    ) -> bool:
        """The Discogs album masters of ``albums`` (the album, then its A-side) by ``artist``
        that ``offered`` keeps (0.7.30; 0.7.87 for a researched candidate and the A-side).
        Returns whether a master was offered.

        0.7.94 (part B): when none is kept, the title a presenter's prefix
        introduces is searched too ("We Invented the Remix" for "P. Diddy & Bad Boy Records
        Present... We Invented the Remix"). With the setting
        ``artwork_discogs_various_artists_master`` ``same_year`` and the album's year, a master
        credited to Various Artists that the gateway keeps (titled as the album, first released
        in its year; the gateway then also searches the album as free text) is the album's own,
        whatever ``offered`` says, and its key is added to ``various_masters``.
        """

        limit = self._maximum_candidates_per_source
        masters_found = False
        searched_keys = {album_title_key(value) for value in albums}
        presented_titles = tuple(
            dict.fromkeys(
                presented
                for value in albums
                if (presented := presented_album_title(value)) is not None
                and album_title_key(presented) not in searched_keys
            )
        )
        for master_gateway in self._album_master_gateways:
            if not within_budget():
                return masters_found
            found: list[CoverArtImage] = []
            master_method = master_gateway.search_album
            various = bool(
                getattr(self, "_various_artists_masters", False)
                and year is not None
                and _accepts_keyword(master_method, "various_artists")
            )
            options: dict[str, Any] = {"various_artists": True} if various else {}
            if _supports_cancellation(master_method):
                options["is_cancelled"] = source_cancelled

            def kept(image: CoverArtImage, *, various: bool = various) -> bool:
                if various and discogs_various_artists_master(image):
                    if various_masters is not None:
                        various_masters.add((image.provider_key, image.image_id))
                    return True
                return offered(image)

            searched_presented: list[str] = []
            try:
                _raise_if_cancelled(is_cancelled)
                for searched in albums:
                    if not within_budget():
                        break
                    found.extend(
                        image
                        for image in master_method(
                            artist=artist, album=searched, year=year, **options
                        )
                        if kept(image)
                    )
                    _raise_if_cancelled(is_cancelled)
                for presented in presented_titles:
                    if found or not within_budget():
                        break
                    searched_presented.append(presented)
                    found.extend(
                        image
                        for image in master_method(
                            artist=artist, album=presented, year=year, **options
                        )
                        if kept(image)
                    )
                    _raise_if_cancelled(is_cancelled)
            except (OSError, RuntimeError, ValueError):
                record_outcome(
                    ArtworkSourceOutcome(
                        master_gateway.provider_name,
                        "failed",
                        "The album-master search was unavailable.",
                    )
                )
                continue
            images = tuple(
                {(image.provider_key, image.image_id): image for image in found}.values()
            )[:limit]
            groups.append((master_gateway.provider_name, images))
            masters_found = masters_found or bool(images)
            record_outcome(
                ArtworkSourceOutcome(
                    master_gateway.provider_name,
                    "succeeded" if images else "no_match",
                    (
                        summary
                        + (f' and by the A-side "{albums[1]}"' if len(albums) > 1 else "")
                        + "".join(
                            f' and by the presented title "{presented}"'
                            for presented in searched_presented
                        )
                        + "."
                    )[:500],
                )
            )
        return masters_found

    def fetch_full_resolution(
        self,
        discovery: ArtworkDiscovery,
        candidate: ArtworkCandidate,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        use_cache: bool = True,
        expected_sha256: str | None = None,
        rendition_fallback: bool = True,
        failed_urls: Mapping[str, str] | None = None,
        accept_rendition: Callable[[bytes], bool] | None = None,
        rendition_report: list[dict[str, Any]] | None = None,
        pinned_rendition_fallback: bool = False,
    ) -> ArtworkImageBytes:
        """Fetch an original only when it belongs to the exact displayed discovery result.

        0.7.65: ``use_cache=False`` downloads the image again instead of taking the bytes the
        image client's memory cache (or the discovery's preview) holds; ``expected_sha256`` is
        a reviewed pin: when a Cover Art Archive original cannot be used, its thumbnails are
        tried in turn and the one whose SHA-256 is the pin is returned (else the largest that
        downloaded, for the caller's pixel-equivalence check).

        0.7.92 (a pinned ``-1200.jpg`` answering HTTP 500): for a reviewed pin
        (``expected_sha256``) a pinned thumbnail's original is tried first, then its other sizes
        (``_archive_renditions``); ``accept_rendition`` (the caller's perceptual check against
        the pin) stops at the first rendition it accepts; ``rendition_report`` receives what was
        tried, which URL served and why (the pinned URL's failure); ``failed_urls`` (URL -> why)
        names pinned renditions that failed recently, which are tried after their siblings
        instead of first; ``rendition_fallback=False`` (setting
        ``reviewed_cover_caa_rendition_fallback`` = ``pinned_url_only``) tries no other
        rendition of a reviewed pin. A discovered cover (no pin) falls back as before.

        0.7.94 (part A; example: Journey "Escape", Cover Art Archive image 33390286058, a
        26.5 MB original, failed every row pinned to it, intermittently: a discovery restored
        without its decoded preview had nothing to fall back to): ``pinned_rendition_fallback``
        (setting ``reviewed_cover_caa_large_original`` = ``pinned_rendition``) answers a reviewed
        pin whose archive original is too large or unsafe to decode with the image's renditions
        in turn, the one whose SHA-256 is the pin (``_reviewed_archive_thumbnail``), every time,
        instead of whichever preview the discovery held or nothing. The original is still asked
        for first (the cover size rule prefers it whenever it decodes); the failure goes to
        ``rendition_report``, so the caller remembers it (``failed_urls``) and the next fetch of
        that original asks for its renditions first (the 0.7.92 branch above).
        """

        _raise_if_cancelled(is_cancelled)
        if candidate not in discovery.candidates:
            raise ValueError("Full-resolution artwork must belong to the validated discovery.")
        image_client = self._provider_image_clients.get(candidate.image.provider_key)
        if image_client is None:
            raise RuntimeError(
                "Full-resolution artwork retrieval is unavailable for this provider."
            )
        archive = candidate.image.provider_key == "coverartarchive"
        fallback_allowed = expected_sha256 is None or rendition_fallback
        pin_fallback = (
            archive
            and expected_sha256 is not None
            and rendition_fallback
            and pinned_rendition_fallback
        )
        earlier = (failed_urls or {}).get(candidate.image.image_url)
        if archive and expected_sha256 is not None and rendition_fallback and earlier:
            # 0.7.92: the pinned rendition failed recently; its siblings first, then it again.
            return self._archive_thumbnail_instead(
                candidate,
                image_client,
                is_cancelled,
                use_cache=use_cache,
                expected_sha256=expected_sha256,
                failure=f"failed earlier ({earlier})",
                retry_pinned=True,
                accept_rendition=accept_rendition,
                rendition_report=rendition_report,
            )
        try:
            result = _fetch_image(
                image_client,
                candidate.image.image_url,
                maximum_bytes=_MAX_FULL_IMAGE_BYTES,
                is_cancelled=is_cancelled,
                use_cache=use_cache,
            )
        except ProviderResponseError as exc:
            # Discovery already decoded the provider's highest-ranked bounded
            # rendition. If the original is a pixel bomb or simply outside the
            # supported decoder envelope, that safe rendition—not the unsafe
            # original—is the actionable proposal.
            if not isinstance(exc, ProviderResponseSizeError):
                if not archive or not fallback_allowed:
                    raise
                # 0.7.31: an archive original whose bytes are no decodable image (an HTML error
                # page served as image/jpeg) is replaced by its own largest thumbnail.
                return self._archive_thumbnail_instead(
                    candidate,
                    image_client,
                    is_cancelled,
                    use_cache=use_cache,
                    expected_sha256=expected_sha256,
                    failure="not a usable image",
                    accept_rendition=accept_rendition,
                    rendition_report=rendition_report,
                )
            if pin_fallback:
                # 0.7.94 (part A): an original too large or unsafe to decode: the rendition whose
                # SHA-256 is the pin, deterministically (never whichever preview was at hand).
                return self._archive_thumbnail_instead(
                    candidate,
                    image_client,
                    is_cancelled,
                    use_cache=use_cache,
                    expected_sha256=expected_sha256,
                    failure=_rendition_failure(exc),
                    accept_rendition=accept_rendition,
                    rendition_report=rendition_report,
                )
            if candidate.thumbnail is None or candidate.thumbnail.final_url is None:
                raise RuntimeError(
                    "This artwork candidate was removed because no safely decoded rendition "
                    "is available for embedding."
                ) from None
            result = replace(candidate.thumbnail, url=candidate.image.image_url)
        except ProviderHttpError as exc:
            # 0.7.19: the Cover Art Archive's full-size original can fail with HTTP 5xx while
            # its derived thumbnails of the same image still serve (tranche 18, Garth Brooks
            # "Sevens"). The largest thumbnail of that image ID is the same reviewed cover.
            # 0.7.31: likewise an original that is gone (HTTP 404 or 410). 0.7.65: and one the
            # transport could not reach (a connection or read failure, no HTTP status). 0.8.37
            # (part LA): and one the archive refused or rate-limited (HTTP 403 or 429).
            if not archive or not _archive_original_unavailable(exc) or not fallback_allowed:
                raise
            return self._archive_thumbnail_instead(
                candidate,
                image_client,
                is_cancelled,
                use_cache=use_cache,
                expected_sha256=expected_sha256,
                failure=_rendition_failure(exc),
                accept_rendition=accept_rendition,
                rendition_report=rendition_report,
            )
        _raise_if_cancelled(is_cancelled)
        return result

    def fetch_rendition(
        self,
        provider_key: str,
        url: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        use_cache: bool = True,
    ) -> ArtworkImageBytes:
        """One rendition of a provider's image through that provider's image client (0.7.86).

        A larger sibling of a reviewed pin (``application/cover_renditions``); the client's
        allow-list, redirect validation, rate limit, size limit and decode all apply. The caller
        decides whether it is the same image (its perceptual hash).
        """

        image_client = self._provider_image_clients.get(provider_key)
        if image_client is None:
            raise RuntimeError("Artwork retrieval is unavailable for this provider.")
        return _fetch_image(
            image_client,
            url,
            maximum_bytes=_MAX_FULL_IMAGE_BYTES,
            is_cancelled=is_cancelled,
            use_cache=use_cache,
        )

    def fetch_accept_variants(
        self,
        provider_key: str,
        url: str,
        accepts: Sequence[str | None],
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[tuple[str | None, ArtworkImageBytes], ...]:
        """0.7.85: ``url`` fetched again with each Accept header of ``accepts`` (uncached).

        A reviewed Discogs pin's SHA-256 named the bytes of the reviewer's own download; the
        image proxy answers one signed URL with other bytes by the request's Accept header, so
        the reviewer's bytes are reproduced by asking as the reviewer's client asked. Only a
        provider image client that takes ``accept`` is asked; a failed request is left out.
        """

        image_client = self._provider_image_clients.get(provider_key)
        if image_client is None or not _accepts_keyword(image_client.fetch, "accept"):
            return ()
        found: list[tuple[str | None, ArtworkImageBytes]] = []
        fetch = cast(Callable[..., ArtworkImageBytes], image_client.fetch)
        for accept in accepts:
            _raise_if_cancelled(is_cancelled)
            try:
                found.append(
                    (
                        accept,
                        fetch(
                            url,
                            maximum_bytes=_MAX_FULL_IMAGE_BYTES,
                            is_cancelled=is_cancelled,
                            accept=accept,
                        ),
                    )
                )
            except (ProviderHttpError, ProviderResponseError, RuntimeError, OSError, ValueError):
                continue
        return tuple(found)

    def _archive_thumbnail_instead(
        self,
        candidate: ArtworkCandidate,
        image_client: ArtworkImageGateway,
        is_cancelled: Callable[[], bool] | None,
        *,
        use_cache: bool = True,
        expected_sha256: str | None = None,
        failure: str | None = None,
        retry_pinned: bool = False,
        accept_rendition: Callable[[bytes], bool] | None = None,
        rendition_report: list[dict[str, Any]] | None = None,
    ) -> ArtworkImageBytes:
        """The largest thumbnail of an archive image whose original cannot be used (0.7.31).

        Example (a cover pre-review): Cover Art Archive release ee60da03, image
        2442740197, was recommended from its decoded 500 px thumbnail; its original answers HTTP
        500 with a 170-byte HTML page typed image/jpeg. Discovery decodes a preview rendition, not
        the original, so the original is checked when the cover is picked for embedding.
        A reviewed pin (0.7.65) tries every thumbnail for the pinned one; 0.7.92: with the
        caller's check and report (``fetch_full_resolution``).
        """

        result = (
            self._largest_archive_thumbnail(
                candidate, image_client, is_cancelled, use_cache=use_cache
            )
            if expected_sha256 is None
            else self._reviewed_archive_thumbnail(
                candidate,
                image_client,
                is_cancelled,
                expected_sha256=expected_sha256,
                use_cache=use_cache,
                failure=failure,
                retry_pinned=retry_pinned,
                accept_rendition=accept_rendition,
                rendition_report=rendition_report,
            )
        )
        _raise_if_cancelled(is_cancelled)
        return result

    @staticmethod
    def _archive_renditions(candidate: ArtworkCandidate) -> list[str]:
        """The Cover Art Archive renditions of the candidate's own image, largest first.

        0.7.92: a pinned thumbnail URL's original (``"original"``, 0.7.69) comes
        first, then the thumbnails from 1200 px down; an original's thumbnails from 1200 px
        down. Never the URL that already failed (the candidate's ``image_url``).
        """

        sized = sorted(
            ((int(key), url) for key, url in candidate.image.thumbnail_urls if key.isdecimal()),
            reverse=True,
        )
        original = [url for key, url in candidate.image.thumbnail_urls if key == "original"]
        named = [
            url
            for preferred in ("large", "small")
            for key, url in candidate.image.thumbnail_urls
            if key == preferred
        ]
        renditions = [
            url
            for url in dict.fromkeys([*original, *(url for _size, url in sized), *named])
            if url != candidate.image.image_url
        ]
        if not renditions:
            raise RuntimeError(
                "The Cover Art Archive original failed and no thumbnail of it is available."
            )
        return renditions

    @staticmethod
    def _largest_archive_thumbnail(
        candidate: ArtworkCandidate,
        image_client: ArtworkImageGateway,
        is_cancelled: Callable[[], bool] | None,
        *,
        use_cache: bool = True,
    ) -> ArtworkImageBytes:
        """The largest Cover Art Archive thumbnail (1200 px) of the candidate's own image."""

        largest = ArtworkDiscoveryService._archive_renditions(candidate)[0]
        thumbnail = candidate.thumbnail
        if use_cache and thumbnail is not None and largest in {thumbnail.url, thumbnail.final_url}:
            # Discovery already downloaded and fully decoded exactly this rendition.
            return replace(thumbnail, url=candidate.image.image_url)
        fetched = _fetch_image(
            image_client,
            largest,
            maximum_bytes=_MAX_FULL_IMAGE_BYTES,
            is_cancelled=is_cancelled,
            use_cache=use_cache,
        )
        return replace(
            fetched,
            url=candidate.image.image_url,
            final_url=fetched.final_url or largest,
        )

    @staticmethod
    def _reviewed_archive_thumbnail(
        candidate: ArtworkCandidate,
        image_client: ArtworkImageGateway,
        is_cancelled: Callable[[], bool] | None,
        *,
        expected_sha256: str,
        use_cache: bool = True,
        failure: str | None = None,
        retry_pinned: bool = False,
        accept_rendition: Callable[[bytes], bool] | None = None,
        rendition_report: list[dict[str, Any]] | None = None,
    ) -> ArtworkImageBytes:
        """A reviewed archive cover whose pinned rendition failed: another rendition (0.7.65).

        Each other rendition of the image is tried (0.7.92: a pinned thumbnail's original first,
        then 1200, 500 and 250 px) and the one whose SHA-256 is the reviewed pin, or (0.7.92)
        the first ``accept_rendition`` accepts (the caller's perceptual check against the pin),
        is returned at once. When none is (the pin names the embedded rendition, or no
        reference of the pinned picture exists), the first rendition that downloaded is returned
        and the caller's check decides; a pin is never satisfied by anything else.
        ``retry_pinned`` (0.7.92: the pinned URL failed recently) tries the pinned URL itself
        last. ``rendition_report`` receives one entry: the pinned URL, its ``failure``, each
        rendition ``tried`` with its outcome, the ``url`` returned and how it was verified
        (``verified_by``: ``sha256``, ``perceptual_hash`` or None when the caller decides).
        """

        expected = expected_sha256.lower()
        thumbnail = candidate.thumbnail
        pinned = candidate.image.image_url
        first: tuple[ArtworkImageBytes, str] | None = None
        error: ProviderHttpError | ProviderResponseError | None = None
        tried: list[dict[str, str]] = []
        report: dict[str, Any] = {
            "pinned_url": pinned,
            "failure": failure,
            "tried": tried,
            "url": None,
            "verified_by": None,
        }

        def finish(
            found: ArtworkImageBytes, rendition: str, verified_by: str | None
        ) -> ArtworkImageBytes:
            report["url"] = rendition
            report["verified_by"] = verified_by
            if rendition_report is not None:
                rendition_report.append(report)
            return found

        renditions = ArtworkDiscoveryService._archive_renditions(candidate)
        if retry_pinned:
            renditions = [*renditions, pinned]
        for rendition in renditions:
            _raise_if_cancelled(is_cancelled)
            if (
                use_cache
                and thumbnail is not None
                and rendition in {thumbnail.url, thumbnail.final_url}
            ):
                fetched = thumbnail
            else:
                try:
                    fetched = _fetch_image(
                        image_client,
                        rendition,
                        maximum_bytes=_MAX_FULL_IMAGE_BYTES,
                        is_cancelled=is_cancelled,
                        use_cache=use_cache,
                    )
                except (ProviderHttpError, ProviderResponseError) as exc:
                    error = exc
                    tried.append({"url": rendition, "outcome": _rendition_failure(exc)})
                    continue
            found = replace(
                fetched,
                url=pinned,
                final_url=fetched.final_url or rendition,
            )
            if hashlib.sha256(fetched.data).hexdigest() == expected:
                tried.append({"url": rendition, "outcome": "sha256"})
                return finish(found, rendition, "sha256")
            if rendition == pinned:
                # 0.7.92: the pinned URL answers again; its bytes go to the caller's check.
                tried.append({"url": rendition, "outcome": "downloaded"})
                return finish(found, rendition, None)
            if accept_rendition is not None and accept_rendition(fetched.data):
                tried.append({"url": rendition, "outcome": "perceptual_hash"})
                return finish(found, rendition, "perceptual_hash")
            tried.append({"url": rendition, "outcome": "downloaded"})
            if first is None:
                first = (found, rendition)
        if first is not None:
            return finish(first[0], first[1], None)
        if rendition_report is not None:
            rendition_report.append(report)
        if error is not None:
            raise error
        raise RuntimeError(
            "The Cover Art Archive original failed and no thumbnail of it is available."
        )


def _rendition_failure(error: ProviderHttpError | ProviderResponseError) -> str:
    """Why one Cover Art Archive rendition failed, in a few words (0.7.92; never a body)."""

    if isinstance(error, ProviderHttpError):
        if error.status is not None:
            return f"HTTP {error.status}"
        if error.failure_kind == "not_sent":
            return str(error).rstrip(".")
        return "transport failure" if error.failure_kind == "network" else str(error.failure_kind)
    if isinstance(error, ProviderResponseSizeError):
        return TOO_LARGE_RENDITION
    return "not a usable image"


def _archive_original_unavailable(error: ProviderHttpError) -> bool:
    """A Cover Art Archive original that failed while its thumbnails may still serve.

    0.8.37 (part LA): HTTP 403 and 429 too. The original is the uploaded file on the Internet
    Archive's storage, which refuses or rate-limits it now and then; its thumbnails are the same
    image, so a picked cover is embedded from its largest thumbnail instead of deferring the
    album change. The size minimum and the reviewed SHA-256 still apply to the thumbnail.
    """

    if error.status is None:
        # 0.7.65: a transport failure (connection, read or timeout), not a policy refusal.
        return error.failure_kind == "network"
    return (
        500 <= error.status <= 599
        or error.status in _GONE_ORIGINAL_STATUSES
        or error.status in _REFUSED_ORIGINAL_STATUSES
    )


@phase_timing.timed("artwork_fetch", label="cover download", counter="artwork_fetches")
def _fetch_image(
    image_client: ArtworkImageGateway,
    url: str,
    *,
    maximum_bytes: int,
    is_cancelled: Callable[[], bool] | None,
    use_cache: bool,
) -> ArtworkImageBytes:
    """One image client fetch with the keywords the client takes (0.7.65: ``use_cache``)."""

    fetch_method = image_client.fetch
    options: dict[str, Any] = {}
    if is_cancelled is not None:
        options["is_cancelled"] = is_cancelled
    if not use_cache and _accepts_keyword(fetch_method, "use_cache"):
        options["use_cache"] = False
    return fetch_method(url, maximum_bytes=maximum_bytes, **options)


def _raise_if_cancelled(is_cancelled: Callable[[], bool] | None) -> None:
    if is_cancelled is not None and is_cancelled():
        raise ArtworkDiscoveryCancelled("Artwork retrieval was cancelled.")


def _supports_cancellation(method: object) -> bool:
    """Keep legacy/test gateway doubles compatible while production receives the shared deadline."""

    return _accepts_keyword(method, "is_cancelled")


def _accepts_keyword(method: object, name: str) -> bool:
    """Whether a gateway method takes keyword ``name`` (older gateway doubles do not)."""

    if not callable(method):
        return False
    try:
        return name in signature(method).parameters
    except (TypeError, ValueError):
        return False


# 0.7.30: bounds of the reviewer-album search. At most two matched album groups, the editions
# dated in a group's first year or the next, and three Cover Art Archive lookups per discovery.
_REVIEWER_ALBUM_GROUPS = 2
_REVIEWER_ALBUM_EDITIONS = 4
_REVIEWER_ALBUM_ARCHIVE_LOOKUPS = 3
_REVIEWER_ALBUM_ARTIST_RESULTS = 5
_REVIEWER_ALBUM_TITLE_RESULTS = 25
# A group or master first released more than this many years after the reviewer's year is not
# the album the reviewer named.
_REVIEWER_ALBUM_LATER_YEARS = 2


def find_reviewer_album_editions(
    release_groups: ArtworkReleaseGroupGateway,
    archive: CoverArtReleaseGateway,
    *,
    album: str,
    artist: str,
    acts: tuple[str | None, ...],
    year: int | None,
    aliases_match: Callable[[str, str], bool] | None = None,
    maximum_images: int = 6,
    is_cancelled: Callable[[], bool] | None = None,
) -> ReviewerAlbumEditions:
    """The MusicBrainz album a reviewer named and its earliest editions' fronts (0.7.30).

    ``artist`` is the album artist (else the artist) and ``acts`` the candidate's artist and
    album artist. The album group is searched by album and artist, then by the album's (main)
    title alone, because a credit spelled another way never matches the artist phrase
    ("Page & Plant" for MusicBrainz's "Jimmy Page & Robert Plant"). A group matches by
    ``album_titles_match`` and by act: ``credits_name_same_act`` or the MusicBrainz alias graph,
    or any act's for a soundtrack or compilation (credited to others by nature). An Album group
    outranks a
    single of the same name, and the year nearest the reviewer's wins. Its official editions
    titled as the album (any, when none is) and dated in the group's first year or the next are
    the original editions; the Cover Art Archive fronts of those with a front are read.

    Example: "The Kings Are Here" (1980) is MusicBrainz group 950c1bba; the deep artwork
    search read its 2000 "The Kings Are Here and More" CD and an undated US CD and never reached
    the 1980 Canadian LP (643c66b4), whose front is now the first cover offered.
    """

    search = getattr(release_groups, "search_album_release_groups", None)
    dated = getattr(release_groups, "release_group_dated_releases", None)
    if not callable(search) or not callable(dated):
        return ReviewerAlbumEditions(summary="The album-group gateway cannot search album titles.")
    failed = False
    matched: tuple[ReviewerAlbumSearchHit, ...] = ()
    queries: tuple[tuple[str, str | None, int], ...] = (
        (album, artist, _REVIEWER_ALBUM_ARTIST_RESULTS),
        # 0.7.94: the main title, else the title a presenter's prefix introduces.
        (
            main_album_title(album) or presented_album_title(album) or album,
            None,
            _REVIEWER_ALBUM_TITLE_RESULTS,
        ),
    )
    for query_album, query_artist, limit in queries:
        try:
            _raise_if_cancelled(is_cancelled)
            hits = (
                search(
                    album=query_album, artist=query_artist, limit=limit, is_cancelled=is_cancelled
                )
                if _supports_cancellation(search)
                else search(album=query_album, artist=query_artist, limit=limit)
            )
        except (OSError, RuntimeError, ValueError):
            failed = True
            continue
        matched = reviewer_album_groups(
            tuple(hits), album=album, acts=acts, year=year, aliases_match=aliases_match
        )
        if matched:
            break
    if not matched:
        return ReviewerAlbumEditions(
            failed=failed,
            summary=(
                "The MusicBrainz album search was unavailable."
                if failed
                else "No MusicBrainz album group of this title by the album's act was found."
            ),
        )
    originals: list[str] = []
    images: list[CoverArtImage] = []
    lookups = 0
    for hit in matched:
        try:
            _raise_if_cancelled(is_cancelled)
            releases: tuple[ReviewerAlbumRelease, ...] = tuple(
                dated(hit.release_group_id, is_cancelled=is_cancelled)
                if _supports_cancellation(dated)
                else dated(hit.release_group_id)
            )
        except (OSError, RuntimeError, ValueError):
            failed = True
            continue
        editions = reviewer_album_original_editions(releases, album=album, group_title=hit.title)
        for edition in editions:
            if edition.release_id not in originals:
                originals.append(edition.release_id)
            if (
                edition.has_front is False
                or lookups >= _REVIEWER_ALBUM_ARCHIVE_LOOKUPS
                or len(images) >= maximum_images
            ):
                continue
            lookups += 1
            try:
                _raise_if_cancelled(is_cancelled)
                release_method = archive.release
                release = (
                    release_method(edition.release_id, is_cancelled=is_cancelled)
                    if _supports_cancellation(release_method)
                    else release_method(edition.release_id)
                )
            except (OSError, RuntimeError, ValueError):
                failed = True
                continue
            images.extend(
                replace(image, provider_url=release.provenance_url)
                for image in release.ranked_images
                if is_front_cover(image)
            )
    titles = ", ".join(f'"{hit.title}" ({hit.first_release_date or "undated"})' for hit in matched)
    return ReviewerAlbumEditions(
        release_group_ids=tuple(hit.release_group_id for hit in matched),
        original_release_ids=tuple(originals),
        images=tuple(images[:maximum_images]),
        failed=failed,
        album_group=any((hit.primary_type or "").casefold() == "album" for hit in matched),
        summary=(
            f"MusicBrainz album {titles}: the Cover Art Archive fronts of its earliest official "
            "editions were found."
            if images
            else f"MusicBrainz album {titles}: none of its earliest official editions has a "
            "Cover Art Archive front."
            if originals
            else f"MusicBrainz album {titles} has no dated official edition."
        )[:500],
    )


def reviewer_album_groups(
    hits: tuple[ReviewerAlbumSearchHit, ...],
    *,
    album: str,
    acts: tuple[str | None, ...],
    year: int | None,
    aliases_match: Callable[[str, str], bool] | None = None,
) -> tuple[ReviewerAlbumSearchHit, ...]:
    """The album groups among search hits that are the reviewer's album (0.7.30).

    Title by ``album_titles_match``; act by ``credits_name_same_act`` or the alias graph, else
    any act's when the reviewer's album is a soundtrack or compilation (by its title, or a
    "Various Artists" album artist) and no group is the act's. Album groups
    outrank others of the name (Sandy Posey's 1967 album "I Take It Back", not the single), then
    the first-release year nearest ``year``; groups of that nearest year are kept (at most two).
    A group first released more than two years after ``year`` is another album of the title.
    """

    named_acts = [name for value in acts if (name := " ".join((value or "").split()))]
    titled = [hit for hit in hits if album_titles_match(hit.title, album)]

    def same_act(hit: ReviewerAlbumSearchHit) -> bool:
        return any(credits_name_same_act(hit.artist_credit, act) for act in named_acts) or (
            aliases_match is not None
            and any(aliases_match(hit.artist_credit, act) for act in named_acts)
        )

    owned = [hit for hit in titled if same_act(hit)]
    if not owned and (
        looks_like_compilation_title(album)
        or any(act.casefold() in _GENERIC_ARTWORK_ARTISTS for act in named_acts)
    ):
        # A soundtrack or compilation the reviewer named is credited to others by nature; a
        # compilation of the act's album title by others is not the act's album ("Sing We Now of
        # Christmas" by the Lawrence Children's Choir for the Harry Simeone Chorale's).
        owned = titled
    if not owned:
        return ()
    if year is not None:
        # A group first released years after the reviewer's year is a later album of that title
        # (the Hollies' 1992 "He Ain't Heavy, He's My Brother" for the 1969 LP).
        owned = [
            hit
            for hit in owned
            if hit.year is None or hit.year <= year + _REVIEWER_ALBUM_LATER_YEARS
        ]
    albums = [hit for hit in owned if (hit.primary_type or "").casefold() == "album"]
    pool = albums or owned
    if not pool:
        return ()

    def distance(hit: ReviewerAlbumSearchHit) -> int:
        if year is None:
            return 0
        return 100 if hit.year is None else abs(hit.year - year)

    ranked = sorted(
        enumerate(pool),
        key=lambda item: (distance(item[1]), item[1].first_release_date or "9999", item[0]),
    )
    nearest = distance(ranked[0][1])
    return tuple(hit for _index, hit in ranked if distance(hit) == nearest)[:_REVIEWER_ALBUM_GROUPS]


def reviewer_album_original_editions(
    releases: tuple[ReviewerAlbumRelease, ...], *, album: str, group_title: str
) -> tuple[ReviewerAlbumRelease, ...]:
    """A group's original editions: titled as the album, dated in its first year or the next.

    An edition retitled for a reissue ("The Kings Are Here and More") is not one of them unless
    no edition carries the album's title. Undated editions are not original editions.
    """

    titled = [
        release
        for release in releases
        if album_titles_match(release.title, album)
        or album_titles_match(release.title, group_title)
    ] or list(releases)
    dated = sorted(
        (release for release in titled if release.year is not None),
        key=lambda release: (release.date or "", release.release_id),
    )
    if not dated:
        return ()
    first_year = dated[0].year or 0
    return tuple(
        release for release in dated if release.year is not None and release.year <= first_year + 1
    )[:_REVIEWER_ALBUM_EDITIONS]


_CONSENSUS_MAX_DHASH_DISTANCE = 12
# 0.7.35: a Plex poster or local image this close to the file's own embedded cover is that cover
# (the bound of the Plex comparison's ``same_image`` artwork status).
_OWN_COVER_MAX_DHASH_DISTANCE = 8
# Artwork the library itself shows: the track's folder and siblings, its current Plex album.
_CONTEXTUAL_ARTWORK_PROVIDERS = frozenset({"local", "plex"})
_TINY_PREVIEW_EDGE = 400
_DIGITAL_MASTER_PROVIDERS = frozenset({"deezer", "itunes"})
# 0.7.31: HTTP statuses of a Cover Art Archive original that is gone while its thumbnails serve.
_GONE_ORIGINAL_STATUSES = frozenset({404, 410})
# 0.8.37 (part LA): an original the archive's storage refused (403) or rate-limited (429) while
# its thumbnails, served from the archive's own image server, still answer.
_REFUSED_ORIGINAL_STATUSES = frozenset({403, 429})
_FULL_RESOLUTION_PREVIEW_PROVIDERS = frozenset({"itunes"})
# Providers whose comment is "<artist> · <their album title>".
_TITLED_ARTWORK_PROVIDERS = frozenset({"deezer", "discogs", "itunes", "lastfm", "theaudiodb"})
# Catalogs whose artwork search matches an album by its title (0.7.24).
_TITLE_SEARCHED_ARTWORK_PROVIDERS = frozenset({"deezer", "itunes", "lastfm", "theaudiodb"})
# Candidate artists that name no act, so no album can be another act's (0.7.24).
_GENERIC_ARTWORK_ARTISTS = frozenset(
    {"various artists", "various artist", "various", "va", "unknown artist", "unknown"}
)
# A Cover Art Archive front may also be the booklet's front page; any other type in the same
# scan (obi strip, hype sticker, spine, back, disc, unedited photo...) makes it a lesser copy.
_CLEAN_FRONT_TYPES = frozenset({"front", "booklet"})
_SINGLE_MARKER = re.compile(r"(?<![\w'])(?:single|ep|maxi[- ]single)(?![\w'])", re.IGNORECASE)
_EDITION_MARKER = re.compile(
    r"(?<![\w'])(?:deluxe|anniversary|limited|expanded|promo(?:tional)?|edition|special|"
    r"collector'?s|legacy|bonus|reissue|re-issue)(?![\w'])",
    re.IGNORECASE,
)
_REMASTER_MARKER = re.compile(r"(?<![\w'])(?:remaster(?:ed)?|version)(?![\w'])", re.IGNORECASE)
# Edition penalties (0.7.19). Lower is better; agreement only orders covers within one tier.
_PENALTY_OTHER_EDITION = 1
_PENALTY_REMASTER_TITLE = 1
_PENALTY_EDITION_TITLE = 2
_PENALTY_CONTAMINATED_FRONT = 2
_PENALTY_TITLE_MISMATCH = 3
# 0.7.69 (roadmap 4): a modern store graphic of a pre-1970 single, beside an image of the
# release itself (an archive scan or a Discogs image) of another design.
_PENALTY_STORE_GRAPHIC = 2
_PRE_LP_SINGLE_LAST_YEAR = PRE_LP_LAST_YEAR
_RELEASE_KIND_LABELS: dict[str, str] = {
    "single": "a single",
    "ep": "an EP",
    "pre_1970": "a release before 1970",
}
_PHYSICAL_RELEASE_PROVIDERS = frozenset({"coverartarchive", "discogs"})


@dataclass(frozen=True, slots=True)
class ArtworkRankingContext:
    """What the Review candidate says its cover belongs to (0.7.19 edition-aware ranking).

    ``release_date``/``original_release_date`` identify a matched release that is a later
    reissue of the album (a 2022 box set, a 1999 Australian Christmas edition); its cover
    then yields to the MusicBrainz album group's representative cover.

    ``original_release_ids`` (0.7.30) are the earliest official editions of the album a reviewer
    named (``find_reviewer_album_editions``): their archive covers are the album's own, the
    group's representative cover comes next, and another edition's cover of a different design
    yields to them.
    """

    album: str | None = None
    release_id: str | None = None
    release_group_id: str | None = None
    release_date: str | None = None
    original_release_date: str | None = None
    original_release_ids: tuple[str, ...] = ()
    # 0.7.69 (roadmap 4, setting artwork_edition_ranking): the song's title (a single is titled
    # as its song), the edition the candidate or the file names ("clean" or "explicit"; without
    # one the candidate release's own archive front decides, else nothing moves), and whether the
    # edition-aware rules apply at all.
    title: str | None = None
    explicitness: EditionAdvisory | None = None
    edition_ranking: bool = True
    # 0.7.70: the candidate release's MusicBrainz types (the primary type first), when known.
    release_types: tuple[str, ...] = ()
    # 0.7.90 (ruling an, artwork_original_country_front): each edition's country (release id,
    # folded) and the album's original country (its earliest official release's); an archive
    # front of another country's edition ranks below every original-country front.
    release_countries: Mapping[str, str] = field(default_factory=dict)
    original_country: str | None = None

    @property
    def release_is_reissue(self) -> bool:
        released = _year(self.release_date)
        original = _year(self.original_release_date)
        return released is not None and original is not None and released > original

    @property
    def pre_lp_single(self) -> bool:
        """The candidate is a single released before 1970 (0.7.69): titled as its song; since
        0.7.70 also an EP or a MusicBrainz Single or EP group, and never an Album group."""

        year = _year(self.original_release_date) or _year(self.release_date)
        return bool(
            year is not None
            and year <= _PRE_LP_SINGLE_LAST_YEAR
            and single_release_kind(
                release_types=self.release_types, album=self.album, title=self.title
            )
            in {"single", "ep"}
        )


def is_front_cover(image: CoverArtImage) -> bool:
    """A front cover by type. A Cover Art Archive image counts only when typed Front.

    The archive flags one primary image per release ``front``; a second clean "Front" scan (the
    same sleeve without its obi or promo sticker) is equally a front cover, while a disc, back,
    booklet or obi scan is never one, whatever flag a provider sets.
    """

    if image.provider_key == "coverartarchive":
        return any(value.casefold() == "front" for value in image.types)
    return image.front


def recommended_artwork_candidate(
    candidates: tuple[ArtworkCandidate, ...] | list[ArtworkCandidate],
) -> ArtworkCandidate | None:
    """The best-ranked front cover, or nothing when no front cover was offered.

    A disc, back, booklet or obi scan is never recommended: an automatic workflow skips the
    cover instead (tranche 18, Garth Brooks "Sevens"). Neither is another act's album
    (``ArtworkCandidate.another_act``, 0.7.24): without the act's own cover the file keeps its
    current one.
    """

    return next(
        (
            candidate
            for candidate in candidates
            if is_front_cover(candidate.image) and not candidate.another_act
        ),
        None,
    )


def artwork_album_artist(image: CoverArtImage) -> str | None:
    """The album artist a catalog provider names for a cover ("<artist> · <album>"), if any."""

    if image.provider_key not in _TITLED_ARTWORK_PROVIDERS or not image.comment:
        return None
    artist, separator, _album = image.comment.partition(" · ")
    return (artist.strip() or None) if separator else None


def artwork_names_another_act(
    image: CoverArtImage,
    artist: str | None,
    *,
    album: str | None = None,
    album_artist: str | None = None,
    aliases_match: Callable[[str, str], bool] | None = None,
) -> bool:
    """The cover's provider names another act than the candidate's as the album's artist (0.7.24).

    Only a catalog searched by album title can answer with another act's album (Apple, Deezer,
    Last.fm, TheAudioDB, and since 0.7.30 a Discogs album master); a Cover Art Archive, linked
    Discogs release or Fanart.tv cover comes from a MusicBrainz release or album group the artist
    and album matched, and a folder, Plex or web cover names no album artist. The candidate's act
    is its ``artist`` and its ``album_artist``. Not another act: a spelling or style variant, a
    featured guest, an accompaniment ("& His Orchestra"), a duet credit that keeps the act
    (``credits_name_same_act``: "Page & Plant" is "Jimmy Page & Robert Plant") or a MusicBrainz
    alias (``aliases_match``). A generic candidate artist ("Various Artists") names no act, and a
    soundtrack or compilation album (Celine Dion's "Sleepless in Seattle: Original Motion Picture
    Soundtrack") is credited to others by nature. A "Various Artists" album of the act's own album
    title is another act's.
    """

    provider_artist = artwork_album_artist(image) if _searched_by_album_title(image) else None
    acts = [name for value in (artist, album_artist) if (name := " ".join((value or "").split()))]
    if (
        provider_artist is None
        or not acts
        or any(act.casefold() in _GENERIC_ARTWORK_ARTISTS for act in acts)
        or (album is not None and looks_like_compilation_title(album))
        or any(credits_name_same_act(provider_artist, act) for act in acts)
    ):
        return False
    return not (
        aliases_match is not None and any(aliases_match(provider_artist, act) for act in acts)
    )


def provider_credit_names_another_act(image: CoverArtImage, acts: tuple[str | None, ...]) -> bool:
    """The act comparison of a researched candidate's store album (0.7.31,
    ``tags_name_another_act``) also says the provider's credit is another act (0.7.94,
    part B).

    One credit's words inside the other's ("Diddy" for "P. Diddy": Deezer's "We Invented The
    Remix"), an act's initials or two joint credits led by the same act are the act. A credit
    that names no act (Various Artists, a name without Latin letters) stays another act's, so
    a Various Artists album of the act's title is still another act's (0.7.24).
    """

    provider_artist = artwork_album_artist(image)
    named = [name for value in acts if (name := " ".join((value or "").split()))]
    if provider_artist is None or not named or tag_artist_names_no_act(provider_artist):
        return True
    return all(tags_name_another_act(provider_artist, act) for act in named)


def _searched_by_album_title(image: CoverArtImage) -> bool:
    """A catalog searched by album title, or a Discogs album master found so (0.7.30), or a
    Discogs single release found by artist and song title (0.7.70)."""

    return image.provider_key in _TITLE_SEARCHED_ARTWORK_PROVIDERS or discogs_searched_image(image)


def mark_store_graphics(
    candidates: list[ArtworkCandidate], context: ArtworkRankingContext | None
) -> list[ArtworkCandidate]:
    """Mark the store graphics of a single, EP or release before 1970 (0.7.70, roadmap 13).

    Apple and Deezer offer a modern graphic for a 1950s-60s single that had no picture sleeve
    (cover-sleeves: 3 holds had only store graphics, 7 only labels). A store image whose design
    no image of the release itself (a Cover Art Archive or Discogs image, not another act's)
    shows is marked ``non_original`` "store_graphic"; one that shares a release image's design
    is that sleeve's digital master and is not marked. The order is unchanged.
    """

    if context is None or not context.pre_lp_single:
        return candidates
    hashes = artwork_design_hashes(candidates)
    physical = [
        index
        for index, candidate in enumerate(candidates)
        if candidate.image.provider_key in _PHYSICAL_RELEASE_PROVIDERS and not candidate.another_act
    ]
    marked: list[ArtworkCandidate] = []
    for index, candidate in enumerate(candidates):
        if candidate.image.provider_key in _DIGITAL_MASTER_PROVIDERS and not any(
            index in hashes and other in hashes and _same_design(hashes[index], hashes[other])
            for other in physical
        ):
            candidate = replace(candidate, non_original="store_graphic")
        marked.append(candidate)
    return marked


def artwork_design_hashes(candidates: list[ArtworkCandidate]) -> dict[int, str]:
    """Perceptual 64-bit difference hash of every front cover's validated preview, by index."""

    return {
        index: digest
        for index, candidate in enumerate(candidates)
        if is_front_cover(candidate.image)
        and candidate.thumbnail is not None
        and (digest := _preview_dhash(candidate.thumbnail.data)) is not None
    }


def cross_provider_agreement(
    candidates: list[ArtworkCandidate], design_hashes: Mapping[int, str] | None = None
) -> dict[int, int]:
    """Map each front cover another provider independently agrees with to its design group."""

    hashes = artwork_design_hashes(candidates) if design_hashes is None else design_hashes
    agreed: set[int] = set()
    group_of = {index: index for index in hashes}

    def root(index: int) -> int:
        while group_of[index] != index:
            group_of[index] = group_of[group_of[index]]
            index = group_of[index]
        return index

    for left, left_hash in hashes.items():
        for right, right_hash in hashes.items():
            if (
                left != right
                and candidates[left].image.provider_key != candidates[right].image.provider_key
                and _same_design(left_hash, right_hash)
            ):
                agreed.update((left, right))
                group_of[root(left)] = root(right)
    return {index: root(index) for index in sorted(agreed)}


def rank_with_cross_provider_consensus(
    candidates: list[ArtworkCandidate],
    context: ArtworkRankingContext | None = None,
    *,
    agreement: Mapping[int, int] | None = None,
    design_hashes: Mapping[int, str] | None = None,
) -> list[ArtworkCandidate]:
    """Rank front covers by edition evidence first, then by cross-provider agreement.

    A single provider can rank a same-title cover from a later lineup or reissue, a disc/label
    scan tagged Front, or a tiny scan first (tranches 14-15: the Supremes later lineup, a
    Culture Beat disc face, 200-302 px scans beside identical 1000 px copies). When front
    covers from different providers match perceptually, that group outranks the rest and,
    within it, a tiny preview yields to a larger copy of the same image and a physical scan
    yields to a store's clean digital master of the same design.

    Agreement is only a signal within one edition tier (0.7.19, tranche 18: 21 of 287 reviewed
    covers were replaced). A design is judged by its best evidence: a provider album titled as
    a single, EP, deluxe/anniversary/limited/expanded/promo edition or remaster, or titled
    differently from the album; a Cover Art Archive front that carries an obi, sticker or
    spine; and an archive cover of another or reissued edition whose design differs from the
    album's own or representative cover each rank below a clean cover of the album's edition,
    however many providers agree on them. A design that an entry marked Single/EP of the
    album's name shares is that single's. Within one design, an unmarked entry precedes an
    edition-titled one. Disc, back, booklet and other non-front scans always rank last.

    ``design_hashes`` and ``agreement`` (index to design group) replace perceptual matching
    for regression fixtures whose preview bytes were not retained.
    """

    hashes = artwork_design_hashes(candidates) if design_hashes is None else dict(design_hashes)
    groups = cross_provider_agreement(candidates, hashes) if agreement is None else dict(agreement)
    member_penalties, design_penalties = _edition_penalties(candidates, groups, hashes, context)
    edition_ranking = context is not None and context.edition_ranking
    # 0.7.69: a store's explicit or clean edition that is not the candidate's.
    other_edition = _other_advisory_editions(candidates, context) if edition_ranking else None
    providers_by_group: dict[int, set[str]] = {}
    for index, group in groups.items():
        providers_by_group.setdefault(group, set()).add(candidates[index].image.provider_key)

    def key(indexed: tuple[int, ArtworkCandidate]) -> tuple[object, ...]:
        index, candidate = indexed
        thumbnail = candidate.thumbnail
        agreed = index in groups
        # Apple's preview is a 100 px rendition of a full-resolution master fetched at embed.
        tiny = candidate.image.provider_key not in _FULL_RESOLUTION_PREVIEW_PROVIDERS and (
            thumbnail is None or min(thumbnail.width, thumbnail.height) < _TINY_PREVIEW_EDGE
        )
        # Within an agreeing group every member shows the same design. A store's digital
        # master renders it clean, while a physical scan can carry a hype sticker, an obi
        # strip, fading or stains (tranche 17: Second Helping, Bossa Nova Hotel, Kick, She's
        # So Unusual, Wolfmother). A store image with a different banner does not agree.
        scan = candidate.image.provider_key not in _DIGITAL_MASTER_PROVIDERS
        # Two designs can each find agreement (Suzanne Vega: the original close-up on Deezer,
        # Apple and the Cover Art Archive; a later EP design on Deezer and Apple). The design
        # more providers agree on wins before any within-group preference (v0.7.3).
        return (
            not is_front_cover(candidate.image),
            # 0.7.24: another act's album of the same title, after the act's own front covers.
            candidate.another_act,
            # 0.7.90 (ruling an): another country's edition only when nothing else is usable.
            _other_country_edition(candidate.image, context),
            design_penalties[index],
            # 0.7.69: the explicit edition of an album whose candidate is the clean one, or the
            # clean edition beside the regular (explicit) one.
            bool(other_edition and other_edition[index]),
            not agreed,
            -len(providers_by_group.get(groups[index], ())) if agreed else 0,
            agreed and tiny,
            # 0.7.69: within one design the original edition's copy (even a scan) before an entry
            # titled Remastered/Expanded/Deluxe/Bonus Track Version/Anniversary.
            member_penalties[index] if edition_ranking else 0,
            agreed and scan,
            # The same design's "(2011 Remaster)" entry before its "Archive Collection" one.
            member_penalties[index],
            _candidate_rank(candidate),
        )

    return [candidate for _index, candidate in sorted(enumerate(candidates), key=key)]


def _edition_penalties(
    candidates: list[ArtworkCandidate],
    groups: Mapping[int, int],
    hashes: Mapping[int, str],
    context: ArtworkRankingContext | None,
) -> tuple[list[int], list[int]]:
    """Return each candidate's own edition penalty and the penalty of its design."""

    edition_ranking = context is not None and context.edition_ranking
    members = [
        max(
            _title_penalty(candidate.image, context),
            _contamination_penalty(candidate.image, comments=edition_ranking),
        )
        for candidate in candidates
    ]
    if edition_ranking and context is not None and context.pre_lp_single:
        _penalize_store_graphics(candidates, hashes, members)
    tiers = [_caa_edition_tier(candidate.image, context) for candidate in candidates]
    # The album's own cover is known when its representative (or original-era own-release)
    # clean front is on offer. An archive cover of another or reissued edition yields to it
    # unless it shows the same design (a larger CD-reissue scan of the original LP sleeve).
    preferred = [
        index
        for index, (tier, candidate) in enumerate(zip(tiers, candidates, strict=True))
        if tier == 0
        and is_front_cover(candidate.image)
        and not _contamination_penalty(candidate.image, comments=edition_ranking)
    ]
    # 0.7.30: for a reviewer's album whose original editions are known, every cover of another
    # design yields to their fronts: a store's label-supplied reissue art that two stores agree
    # on (The Kings' "The Kings Are Here" on Apple and Deezer) and the file's own folder or Plex
    # cover alike.
    originals_known = context is not None and bool(context.original_release_ids)
    for index, tier in enumerate(tiers):
        if (
            preferred
            and ((tier is not None and tier > 0) or (originals_known and tier != 0))
            and not any(
                index in hashes and other in hashes and _same_design(hashes[index], hashes[other])
                for other in preferred
            )
        ):
            members[index] = max(members[index], _PENALTY_OTHER_EDITION)
    designs = list(members)
    album_key = album_title_key(context.album) if context is not None else ""
    grouped: dict[int, list[int]] = {}
    for index, group in groups.items():
        grouped.setdefault(group, []).append(index)
    for indexes in grouped.values():
        # One unmarked member vouches for the design: an edition entry that merely shares it
        # (an "Expanded Edition" store master of the original sleeve) does not demote it.
        design = min(members[index] for index in indexes)
        # An unmarked store "album" that shares its artwork with an entry marked Single/EP of
        # the same name is that single (tranche 18: Norah Jones "Come Away With Me", Black
        # Sabbath "Paranoid"), unless the album's own archive cover shows the same design.
        if (
            album_key
            and not any(tiers[index] == 0 for index in indexes)
            and any(_is_same_named_single(candidates[index].image, album_key) for index in indexes)
        ):
            design = max(design, _PENALTY_EDITION_TITLE)
        for index in indexes:
            designs[index] = design
    return members, designs


def _same_design(left: str, right: str) -> bool:
    return (int(left, 16) ^ int(right, 16)).bit_count() <= _CONSENSUS_MAX_DHASH_DISTANCE


def _title_penalty(image: CoverArtImage, context: ArtworkRankingContext | None) -> int:
    album = context.album if context is not None else None
    title = _provider_album_title(image)
    if not album or title is None:
        return 0
    album_keys = album_title_keys(album)
    if album_keys and not album_keys.intersection(album_title_keys(title)):
        return _PENALTY_TITLE_MISMATCH
    if _new_marker(_SINGLE_MARKER, title, album) or _new_marker(_EDITION_MARKER, title, album):
        return _PENALTY_EDITION_TITLE
    if _new_marker(_REMASTER_MARKER, title, album):
        return _PENALTY_REMASTER_TITLE
    # 0.7.30: a title that names the album only by its main title or quoted hit ("Aladdin
    # (Originalt Dansk Soundtrack)" for "Aladdin: Original Motion Picture Soundtrack") ranks
    # after one that names it in full.
    strong_album = {album_title_key(album), album_title_key(base_album_title(album))}
    strong_title = {album_title_key(title), album_title_key(base_album_title(title))}
    strong_album.discard("")
    if strong_album and not strong_album.intersection(strong_title):
        return _PENALTY_REMASTER_TITLE
    return 0


def _contamination_penalty(image: CoverArtImage, *, comments: bool = False) -> int:
    """A Cover Art Archive front that also shows an obi, sticker, spine... (its types), or since
    0.7.69 (``comments``) whose comment marks a sticker, obi or hype sticker."""

    if image.provider_key != "coverartarchive" or not is_front_cover(image):
        return 0
    extra = {value.casefold() for value in image.types}.difference(_CLEAN_FRONT_TYPES)
    if extra or (comments and sticker_comment(image.comment)):
        return _PENALTY_CONTAMINATED_FRONT
    return 0


def _penalize_store_graphics(
    candidates: list[ArtworkCandidate], hashes: Mapping[int, str], members: list[int]
) -> None:
    """A pre-1970 single's store graphic ranks below the release's own image (0.7.69).

    Example (single sleeves in a cover review): Apple and Deezer offer a modern
    graphic for a 1950s-60s single that had no picture sleeve, while the release's Cover Art
    Archive or Discogs image is its label. A store image whose design an archive or Discogs
    image of the release shares is that sleeve's digital master and keeps its rank.
    """

    physical = [
        index
        for index, candidate in enumerate(candidates)
        if candidate.image.provider_key in _PHYSICAL_RELEASE_PROVIDERS and not candidate.another_act
    ]
    if not physical:
        return
    for index, candidate in enumerate(candidates):
        if candidate.image.provider_key not in _DIGITAL_MASTER_PROVIDERS:
            continue
        if any(
            index in hashes and other in hashes and _same_design(hashes[index], hashes[other])
            for other in physical
        ):
            continue
        members[index] = max(members[index], _PENALTY_STORE_GRAPHIC)


def _other_advisory_editions(
    candidates: list[ArtworkCandidate], context: ArtworkRankingContext | None
) -> list[bool]:
    """Which candidates are a store's other advisory edition of the album (0.7.69).

    Deezer lists an album's explicit and clean editions as two albums of one title (Crazy Town
    "The Gift of Game": 1206153 and 1206154, the same design but for the Parental Advisory
    logo); Apple marks a clean edition "cleaned". The candidate's edition is the one the
    candidate or the file names (``context.explicitness``); otherwise the one whose image the
    candidate release's own Cover Art Archive front shows (``_advisory_shown_by_release_front``:
    the logo is there or not). Reviewers picked both ways in the recent sets (Eminem, Eve,
    Kanye West with the logo; Crazy Town, Eve 6, Fabolous without), so without either signal
    nothing moves. An image is the other edition only when one of the same album title carries
    the candidate's edition, so an album that exists in one edition is never moved.
    """

    keys = [_advisory_title_key(candidate) for candidate in candidates]
    target = context.explicitness if context is not None else None
    if target is None:
        target = _advisory_shown_by_release_front(candidates, keys, context)
    if target is None:
        return [False] * len(candidates)

    def matches(value: str | None) -> bool:
        return value == "explicit" if target == "explicit" else value in {"clean", "not_explicit"}

    flags: list[bool] = []
    for index, candidate in enumerate(candidates):
        value = candidate.image.explicitness
        if value is None or not keys[index] or matches(value):
            flags.append(False)
            continue
        flags.append(
            any(
                other != index
                and keys[other] == keys[index]
                and matches(candidates[other].image.explicitness)
                for other in range(len(candidates))
            )
        )
    return flags


def _advisory_title_key(candidate: ArtworkCandidate) -> str:
    title = _provider_album_title(candidate.image)
    return "" if title is None else album_title_key(base_album_title(title))


# 0.7.69: the explicit/clean comparison with the release's own front. Twins differ only where
# the advisory logo sits; the front decides when it is clearly nearer one twin there.
_ADVISORY_SAMPLE_EDGE = 48
_ADVISORY_TWIN_DIFFERENCE = 48
_ADVISORY_MIN_PIXELS = 3
_ADVISORY_DECISIVE_RATIO = 0.6
_ADVISORY_DECISIVE_MARGIN = 24.0


def _advisory_shown_by_release_front(
    candidates: list[ArtworkCandidate],
    keys: list[str],
    context: ArtworkRankingContext | None,
) -> EditionAdvisory | None:
    """The edition the candidate release's own archive front shows, or None (0.7.69).

    The reference is the Cover Art Archive front of the candidate's exact release (else the
    album's representative front). For each pair of same-titled store twins (one explicit, one
    not) the pixels where the twins differ (the Parental Advisory logo) are compared with the
    front; the front decides when it is clearly nearer one twin there. Conflicting answers, a
    scan without a preview or twins that do not differ: no answer.
    """

    if context is None:
        return None
    reference = _release_front_sample(candidates, context)
    if reference is None:
        return None
    answers: set[EditionAdvisory] = set()
    for index, candidate in enumerate(candidates):
        if candidate.image.explicitness != "explicit" or not keys[index]:
            continue
        explicit = _advisory_sample(candidate)
        if explicit is None:
            continue
        for other, twin in enumerate(candidates):
            if (
                other == index
                or keys[other] != keys[index]
                or twin.image.explicitness not in {"clean", "not_explicit"}
            ):
                continue
            clean = _advisory_sample(twin)
            if clean is None:
                continue
            mask = [
                pixel
                for pixel in range(len(explicit))
                if abs(explicit[pixel] - clean[pixel]) >= _ADVISORY_TWIN_DIFFERENCE
            ]
            if len(mask) < _ADVISORY_MIN_PIXELS:
                continue
            to_explicit = sum(abs(reference[pixel] - explicit[pixel]) for pixel in mask) / len(mask)
            to_clean = sum(abs(reference[pixel] - clean[pixel]) for pixel in mask) / len(mask)
            if (
                to_explicit <= to_clean * _ADVISORY_DECISIVE_RATIO
                and to_clean - to_explicit >= _ADVISORY_DECISIVE_MARGIN
            ):
                answers.add("explicit")
            elif (
                to_clean <= to_explicit * _ADVISORY_DECISIVE_RATIO
                and to_explicit - to_clean >= _ADVISORY_DECISIVE_MARGIN
            ):
                answers.add("clean")
    return next(iter(answers)) if len(answers) == 1 else None


def _release_front_sample(
    candidates: list[ArtworkCandidate], context: ArtworkRankingContext
) -> tuple[int, ...] | None:
    """The sample of the candidate release's own (else representative) archive front."""

    own: tuple[int, ...] | None = None
    group: tuple[int, ...] | None = None
    for candidate in candidates:
        image = candidate.image
        if image.provider_key != "coverartarchive" or not is_front_cover(image):
            continue
        url = (image.provider_url or "").rstrip("/").casefold()
        if (
            own is None
            and context.release_id
            and url.endswith(f"/release/{context.release_id}".casefold())
        ):
            own = _advisory_sample(candidate)
        elif group is None and "/release-group/" in url:
            group = _advisory_sample(candidate)
    return own if own is not None else group


def _advisory_sample(candidate: ArtworkCandidate) -> tuple[int, ...] | None:
    """A bounded 48 x 48 grayscale sample of a validated preview (no Qt), or None."""

    if candidate.thumbnail is None or not candidate.thumbnail.data:
        return None
    try:
        with Image.open(BytesIO(candidate.thumbnail.data)) as image:
            width, height = image.size
            if not (0 < width <= 8192 and 0 < height <= 8192 and width * height <= 32_000_000):
                return None
            sample = image.convert("L").resize(
                (_ADVISORY_SAMPLE_EDGE, _ADVISORY_SAMPLE_EDGE), resample=Image.Resampling.BOX
            )
            return tuple(sample.tobytes())
    except (Image.DecompressionBombError, OSError, UnidentifiedImageError, ValueError):
        return None


def _other_country_edition(image: CoverArtImage, context: ArtworkRankingContext | None) -> bool:
    """A Cover Art Archive front of an edition issued in another country than the album's
    original one (0.7.90, ruling an). An image without a known edition or country (the release
    group's representative cover, a store or a Discogs image) is never another country's."""

    if context is None or not context.original_country or not context.release_countries:
        return False
    if image.provider_key != "coverartarchive":
        return False
    url = (image.provider_url or "").rstrip("/").casefold()
    if "/release/" not in url:
        return False
    country = context.release_countries.get(url.rsplit("/release/", 1)[1])
    return bool(country) and country != context.original_country


def _caa_edition_tier(image: CoverArtImage, context: ArtworkRankingContext | None) -> int | None:
    """0 for the album's own/representative archive cover, 1 for a reissue, 2 for another.

    ``None`` for an image without MusicBrainz release evidence or without a release context.
    """

    if image.provider_key != "coverartarchive" or context is None:
        return None
    url = (image.provider_url or "").rstrip("/").casefold()
    if context.original_release_ids:
        # 0.7.30: the reviewer's album. Its original editions first, then the representative.
        if any(
            url.endswith(f"/release/{original}".casefold())
            for original in context.original_release_ids
        ):
            return 0
        return 1 if "/release-group/" in url else 2
    if "/release-group/" in url:
        return 0
    if context.release_id and url.endswith(f"/release/{context.release_id}".casefold()):
        return 1 if context.release_is_reissue else 0
    if not context.release_id and not context.release_group_id:
        return None
    return 2


def _is_same_named_single(image: CoverArtImage, album_key: str) -> bool:
    title = _provider_album_title(image)
    return bool(
        title is not None
        and _SINGLE_MARKER.search(title)
        and album_title_key(base_album_title(title)) == album_key
    )


def _provider_album_title(image: CoverArtImage) -> str | None:
    if image.provider_key not in _TITLED_ARTWORK_PROVIDERS or not image.comment:
        return None
    _artist, separator, title = image.comment.partition(" · ")
    return (title.strip() or None) if separator else None


def _new_marker(pattern: re.Pattern[str], title: str, album: str) -> bool:
    """An edition word in the provider title that the album title itself does not contain."""

    album_words = {match.group(0).casefold() for match in pattern.finditer(album)}
    return any(match.group(0).casefold() not in album_words for match in pattern.finditer(title))


def _year(value: str | None) -> int | None:
    if not value or len(value) < 4 or not value[:4].isdigit():
        return None
    return int(value[:4])


@dataclass(frozen=True, slots=True)
class _EmbeddedCoverIdentity:
    """The source file's embedded front cover: its SHA-256 and difference hash (0.7.35)."""

    sha256: str
    dhash: str | None

    def matches(self, data: bytes) -> bool:
        """``data`` is this cover: the same bytes, or the same image re-encoded or resized."""

        if hashlib.sha256(data).hexdigest() == self.sha256:
            return True
        other = _preview_dhash(data) if self.dhash is not None else None
        return (
            self.dhash is not None
            and other is not None
            and (int(self.dhash, 16) ^ int(other, 16)).bit_count() <= _OWN_COVER_MAX_DHASH_DISTANCE
        )


def _embedded_cover_identity(source_path: Path) -> _EmbeddedCoverIdentity | None:
    """The file's embedded front cover, or None when it has none or it cannot be read."""

    try:
        cover = read_media_embedded_front_cover(source_path)
    except (MutagenError, OSError, ValueError):
        return None
    if cover is None or not cover.data:
        return None
    return _EmbeddedCoverIdentity(
        sha256=hashlib.sha256(cover.data).hexdigest(), dhash=_preview_dhash(cover.data)
    )


def _preview_dhash(data: bytes) -> str | None:
    """Bounded 64-bit difference hash of a validated preview (no Qt)."""

    try:
        with Image.open(BytesIO(data)) as image:
            width, height = image.size
            if not (0 < width <= 8192 and 0 < height <= 8192 and width * height <= 32_000_000):
                return None
            sample = image.convert("L").resize((9, 8), resample=Image.Resampling.LANCZOS)
            pixels = list(sample.tobytes())
    except (Image.DecompressionBombError, OSError, UnidentifiedImageError, ValueError):
        return None
    if len(pixels) != 72:
        return None
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | int(pixels[y * 9 + x] > pixels[y * 9 + x + 1])
    return f"{bits:016x}"


def _candidate_rank(candidate: ArtworkCandidate) -> tuple[int, bool, bool, bool, bool, int, int]:
    image = candidate.image
    thumbnail_pixels = (
        candidate.thumbnail.width * candidate.thumbnail.height
        if candidate.thumbnail is not None
        else 0
    )
    front = is_front_cover(image)
    return (
        _artwork_release_context_rank(image),
        not (front and image.approved),
        not front,
        # The archive's primary front before a second clean front scan of the same release.
        not image.front,
        not image.approved,
        -thumbnail_pixels,
        image.image_id,
    )


def _artwork_release_context_rank(image: CoverArtImage) -> int:
    """Prefer structured original-album evidence over current Plex/folder compilation art."""

    if image.provider_key == "coverartarchive":
        return 0
    if image.provider_key in {"itunes", "deezer", "discogs", "fanarttv", "theaudiodb", "lastfm"}:
        return 1
    if image.provider_key in {"local", "plex"}:
        return 2
    return 3


def _candidate_preview_urls(image: CoverArtImage) -> tuple[str, ...]:
    """Return bounded rendition attempts from best declared thumbnail to original fallback."""

    numeric = sorted(
        ((int(key), url) for key, url in image.thumbnail_urls if key.isdecimal()),
        reverse=True,
    )
    named = [
        url
        for preferred_key in ("large", "small")
        for key, url in image.thumbnail_urls
        if key == preferred_key
    ]
    return tuple(
        dict.fromkeys(
            [
                image.preferred_thumbnail_url,
                *(url for _dimension, url in numeric),
                *named,
                image.image_url,
            ]
        )
    )


def _bounded_source_aware_images(
    groups: list[tuple[str, tuple[CoverArtImage, ...]]], maximum: int
) -> tuple[CoverArtImage, ...]:
    unique_groups: list[list[CoverArtImage]] = []
    seen_urls: set[str] = set()
    for _name, images in groups:
        group: list[CoverArtImage] = []
        for image in images:
            if image.image_url in seen_urls:
                continue
            seen_urls.add(image.image_url)
            group.append(image)
        if group:
            unique_groups.append(group)
    selected: list[CoverArtImage] = []
    for group in unique_groups:
        if len(selected) >= maximum:
            break
        selected.append(group.pop(0))
    remaining = [image for group in unique_groups for image in group]
    remaining.sort(
        key=lambda image: (
            not (image.front and image.approved),
            not image.front,
            not image.approved,
            -image.preferred_thumbnail_dimension,
            image.provider_name.casefold(),
            image.image_id,
        )
    )
    selected.extend(remaining[: maximum - len(selected)])
    return tuple(selected)
