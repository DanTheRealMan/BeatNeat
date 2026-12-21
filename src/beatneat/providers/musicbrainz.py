"""Conservative MusicBrainz recording and release chronology gateway."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Final, Literal
from urllib.parse import urlencode
from uuid import UUID

from beatneat import __version__
from beatneat.domain.album_title import ascii_quotes
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import (
    HttpRequest,
    JsonHttpClient,
    ProviderHttpError,
    ProviderResponseError,
)
from beatneat.providers.research_fields import ResearchFields

_MUSICBRAINZ_BASE = "https://musicbrainz.org/ws/2"
# 0.7.78: the public service's documented limit; a self-hosted mirror has its own rate.
PUBLIC_MAX_REQUESTS_PER_SECOND: Final = 1.0
_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_MAX_RELEASES_PER_RECORDING = 256
_RELEASE_PAGE_SIZE = 100
# A MusicBrainz lookup embeds at most 25 linked entities; fewer releases than that are all of them.
_LOOKUP_LINKED_RELEASE_LIMIT = 25
# 0.7.19: ``artist-credits`` also embeds each linked release's own credit, so a complete embedded
# release list carries everything the paged release browse supplies.
_RECORDING_LOOKUP_INC = "artists+artist-credits+releases+release-groups+genres"
_LEGACY_RECORDING_LOOKUP_INC = "artists+releases+release-groups+genres"
_MAX_SEARCH_RESULTS = 25
_MAX_RELEASE_GROUP_SEARCH_RESULTS = 5
_MAX_SONG_RELEASE_GROUP_RESULTS = 25
# 0.7.26: an act's Single release groups are browsed at most this many pages of this size.
_ARTIST_SINGLE_PAGE_SIZE = 100
_ARTIST_SINGLE_PAGES = 2
# 0.8.x (unreleased): a release group's official editions with their recordings are browsed
# this many per page from musicbrainz.org, and fewer from a self-hosted mirror, whose database
# answers a big page slowly when its caches are cold (one such browse took 191 s).
_EDITION_PAGE_SIZE = 25
_MIRROR_EDITION_PAGE_SIZE = 10
_EDITION_BROWSE_LIMIT = 100
_FEATURED_CREDIT_CONNECTORS = ("feat", "featuring", "ft", "with", "introducing", "and")


class RecordingIdentityChangedError(ProviderResponseError):
    """MusicBrainz answered a recording lookup with another recording (0.8.61): the requested
    recording was merged into it (MusicBrainz redirects a merged id to its target)."""


@dataclass(frozen=True, slots=True)
class MusicBrainzRelease:
    """One release context; it is not automatically the preferred or original edition."""

    release_id: str
    title: str
    date: str | None
    country: str | None
    status: str | None
    release_group_id: str | None
    release_group_title: str | None
    release_group_first_release_date: str | None
    secondary_types: tuple[str, ...]
    primary_type: str | None = None
    artist_credit: str | None = None
    # 0.7.69: the release's disambiguation ("clean", "explicit", "club edition"...); None when
    # MusicBrainz has none or the release was read from a cache written before it was kept.
    disambiguation: str | None = None
    # 0.7.73: the names of the release's artist credit, one per credited artist ("Ryuichi
    # Sakamoto", "David Byrne", "Cong Su"); None when unknown (a cache written before 0.7.73 kept
    # only the joined credit).
    artist_credit_names: tuple[str, ...] | None = None
    # 0.7.73: set by Deep Research's album-choice rules, never by the provider: "artist" for a
    # soundtrack credited to the song's artist (ruling e), "mixed" for one credited to the artist
    # and to Various Artists (ruling i). Such a release is the artist's album
    # (``release_policy.is_compilation_context``).
    artist_soundtrack: str | None = None
    # 0.7.90 (ruling aa): set by Deep Research, never by the provider: the act's debut LP, titled
    # as a best-of collection and typed Compilation by MusicBrainz ("The Best of the Sir Douglas
    # Quintet", 1965), is the act's album (``release_policy.is_compilation_context``).
    debut_collection: bool = False
    # 0.7.91: set by Deep Research with ``debut_collection``, never by the provider: which rule
    # made the collection the act's album: "best_of" (ruling aa), "singles" (ruling bk: the act's
    # debut LP collecting its earlier singles) or "showcase" (ruling be: a label showcase album
    # credited to a group name). None means ruling aa (a release marked before 0.7.91).
    collection_rule: str | None = None
    # 0.7.92 (ruling bw): set by Deep Research, never by the provider: the acts of a single split
    # between two acts (A-side first) whose ``artist_credit`` research replaced by the track's own
    # act, so the single counts as that act's; ruling bw then gives its album artist.
    split_single: tuple[str, ...] | None = None
    # The release's own artists can differ from the recording's. Older caches lack this proof.
    artist_identities: tuple[MusicBrainzArtistIdentity, ...] = ()

    def artist_evidence(self) -> list[dict[str, str | None]]:
        """Keep the ID, credit and sort spelling together without duplicating artist profiles."""
        return [
            {
                "artist_id": identity.artist_id,
                "credited_name": identity.credited_name,
                "canonical_name": identity.canonical_name,
                "sort_name": identity.sort_name,
            }
            for identity in self.artist_identities
        ]


@dataclass(frozen=True, slots=True)
class MusicBrainzEditionTrack:
    """One track of an edition: its disc and track position and recording.

    ``first_release_date`` is MusicBrainz's first release date of the track's recording, on any
    release (0.7.26); None when unknown or read from a cache written before it was kept.
    """

    disc: int
    disc_track_count: int
    position: int
    title: str
    recording_id: str
    first_release_date: str | None = None


@dataclass(frozen=True, slots=True)
class MusicBrainzEdition:
    """One official edition of a release group, with its tracklist positions (0.7.8)."""

    release_id: str
    date: str | None
    country: str | None
    disc_count: int
    tracks: tuple[MusicBrainzEditionTrack, ...]

    @property
    def year(self) -> int | None:
        return int(self.date[:4]) if self.date and self.date[:4].isdigit() else None


@dataclass(frozen=True, slots=True)
class MusicBrainzReleaseGroupClassification:
    """Exact web classification for a proposed artist album release group."""

    release_group_id: str
    title: str
    artist_credit: str
    first_release_date: str | None
    primary_type: str
    secondary_types: tuple[str, ...]
    retrieved_at: datetime
    from_cache: bool


@dataclass(frozen=True, slots=True)
class MusicBrainzAlbumSearchHit:
    """One release group an album-title search found, unfiltered (0.7.30).

    The artwork search for a reviewer-supplied album matches the title and act itself (a main
    title before a subtitle, a duo credit, the MusicBrainz alias graph).
    """

    release_group_id: str
    title: str
    artist_credit: str
    first_release_date: str | None
    primary_type: str | None
    secondary_types: tuple[str, ...]

    @property
    def year(self) -> int | None:
        date = self.first_release_date
        return int(date[:4]) if date and date[:4].isdigit() else None


@dataclass(frozen=True, slots=True)
class MusicBrainzDatedRelease:
    """One official release of a release group, its date and Cover Art Archive front (0.7.30).

    ``has_front`` is MusicBrainz's own "cover-art-archive" flag, or None when it did not say;
    artwork discovery opens the Cover Art Archive only for an edition that has a front.
    """

    release_id: str
    title: str
    date: str | None
    country: str | None
    has_front: bool | None

    @property
    def year(self) -> int | None:
        return int(self.date[:4]) if self.date and self.date[:4].isdigit() else None


@dataclass(frozen=True, slots=True)
class MusicBrainzArtistIdentity:
    """One stable MusicBrainz artist identity and its provider-backed display names."""

    artist_id: str | None
    credited_name: str
    canonical_name: str | None = None
    sort_name: str | None = None
    aliases: tuple[str, ...] = ()
    # None marks an older flattened credit. An empty join is meaningful in a joint credit.
    join_phrase: str | None = None


@dataclass(frozen=True, slots=True)
class MusicBrainzRecording:
    """Recording facts and candidate release contexts from MusicBrainz."""

    recording_id: str
    title: str
    artist_credit: str
    duration_ms: int | None
    releases: tuple[MusicBrainzRelease, ...]
    retrieved_at: datetime
    from_cache: bool
    genres: tuple[str, ...] = ()
    artist_identities: tuple[MusicBrainzArtistIdentity, ...] = ()
    # 0.7.79 (part A): the recording's disambiguation ("live, 1984-02-17", "remix", "re-recording");
    # None when MusicBrainz has none or the recording was cached before it was kept.
    disambiguation: str | None = None


@dataclass(frozen=True, slots=True)
class SortNamePage:
    """One recording for the selected release, retaining the saved facts during an outage."""

    recording: MusicBrainzRecording
    unavailable: bool = False


@dataclass(frozen=True, slots=True)
class MusicBrainzSearchHit:
    """One bounded indexed recording-search result, before full chronology enrichment."""

    recording_id: str
    title: str
    artist_credit: str
    duration_ms: int | None
    score: float
    retrieved_at: datetime
    from_cache: bool
    artist_identities: tuple[MusicBrainzArtistIdentity, ...] = ()
    original_album_hint: bool = False
    # 0.7.19: (date, title) of the earliest official soundtrack album among the search result's
    # releases. Research opens only a few recordings of a song, so a soundtrack debut on another
    # MusicBrainz recording of it (Urban Cowboy, 1980, for Johnny Lee "Lookin' for Love") is
    # otherwise never seen.
    soundtrack_debut: tuple[str, str] | None = None


# 0.7.69: the cache keys of MusicBrainz lookups by a fixed id (recording, release-group editions,
# dates and tracklists), cached for ``fixed_id_cache_days``; every other key is a search or a
# listing that grows (an artist's singles) and keeps ``cache_days``.
FIXED_ID_CACHE_KEY_PREFIXES: Final = (
    "recording:",
    "release-group-artwork-editions:",
    "release-group-official-editions-page:",
    "release-group-original-tracklist:",
    "release-group-earliest-tracks:",
    "release-group-official-first-date:",
    "release-group-editions:",
    "release-group-dated-releases:",
)
SAME_AS_CACHE_DAYS: Final = object()


class MusicBrainzGateway:
    """Rate-limited, cached recording lookup using a responsible user agent."""

    provider_name = "MusicBrainz release-group editions"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int | None = 30,
        fixed_id_cache_days: object = SAME_AS_CACHE_DAYS,
        base_url: str | None = None,
        browse_time_limit_seconds: float | None = None,
        research_fields: ResearchFields | None = None,
    ) -> None:
        """``fixed_id_cache_days`` (0.7.69): how long a lookup by a fixed id (a recording, a
        release group's editions, dates and tracklists: ``FIXED_ID_CACHE_KEY_PREFIXES``) stays
        cached; searches keep ``cache_days``. ``None`` never expires; by default the same as
        ``cache_days``.

        ``base_url`` (0.7.78): a self-hosted MusicBrainz mirror's web service (``.../ws/2``,
        ``musicbrainz_web_service_base``); only then may the client's rate exceed the public
        service's one request per second. The cache keys are the same either way: a mirror
        replicates the same database, so its answers and musicbrainz.org's share the cache.
        """

        if cache_days is not None and cache_days < 1:
            raise ValueError("MusicBrainz cache duration must be at least one day.")
        if fixed_id_cache_days is SAME_AS_CACHE_DAYS:
            fixed_days = cache_days
        elif fixed_id_cache_days is None or (
            isinstance(fixed_id_cache_days, int)
            and not isinstance(fixed_id_cache_days, bool)
            and fixed_id_cache_days >= 1
        ):
            fixed_days = fixed_id_cache_days
        else:
            raise ValueError("MusicBrainz fixed-id cache duration must be at least one day.")
        base = _MUSICBRAINZ_BASE if base_url is None else base_url.rstrip("/")
        if base == _MUSICBRAINZ_BASE and (
            http_client.requests_per_second > PUBLIC_MAX_REQUESTS_PER_SECOND
        ):
            raise ValueError("MusicBrainz allows at most one request per second.")
        if not base.endswith("/ws/2"):
            raise ValueError("A MusicBrainz web service base ends with /ws/2.")
        self._base = base
        self._http_client = http_client
        self._cache = cache
        self._research_fields = research_fields or ResearchFields()
        self._now = now
        self._cache_days = cache_days
        self._fixed_id_cache_days = fixed_days
        # 0.8.x (unreleased): the longest one browse request may take in all, its answer
        # included (``HttpRequest.deadline_seconds``; None: unbounded), and the editions per page
        # of the release-group browse (fewer from a mirror).
        if browse_time_limit_seconds is not None and browse_time_limit_seconds <= 0:
            raise ValueError("A browse time limit must be positive.")
        self._browse_seconds = browse_time_limit_seconds
        self._edition_page_size = (
            _EDITION_PAGE_SIZE if base == _MUSICBRAINZ_BASE else _MIRROR_EDITION_PAGE_SIZE
        )
        # Cleared if MusicBrainz ever rejects the release-credit lookup; the gateway then uses the
        # pre-0.7.19 lookup and browses every recording's releases.
        self._lookup_embeds_release_credits = True

    def search_recordings(
        self,
        *,
        title: str,
        artist: str | None = None,
        limit: int = 10,
        release_primary_type: Literal["album"] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[MusicBrainzSearchHit, ...]:
        """Search the indexed recording catalogue using bounded, escaped text cues.

        ``release_primary_type="album"`` keeps recordings on an official Album release (0.7.9:
        the act's album version of a song that search only found on singles and copies).
        """

        clean_title = _required_bounded_text(title, label="search title", max_length=500)
        clean_artist = _bounded_optional_text(artist, label="search artist", max_length=500)
        if not 1 <= limit <= _MAX_SEARCH_RESULTS:
            raise ValueError(f"MusicBrainz search limit must be 1-{_MAX_SEARCH_RESULTS}.")
        title_phrase = _lucene_phrase(clean_title)
        query_text = f'recording:"{title_phrase}"'
        if clean_artist is not None:
            query_text += f' AND artist:"{_lucene_phrase(clean_artist)}"'
        album_only = release_primary_type == "album"
        if album_only:
            query_text += " AND primarytype:album AND status:official"
        cache_identity = hashlib.sha256(
            (
                f"{_normalized_query_identity(clean_title)}\0"
                f"{_normalized_query_identity(clean_artist or '')}\0{limit}"
                + ("\0album" if album_only else "")
            ).encode()
        ).hexdigest()
        # v4 (0.7.19) adds each result's earliest soundtrack album ("soundtrack-debut").
        cache_key = f"recording-search:normalized-v4:{cache_identity}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        if cached is not None:
            return _parse_search_hits(
                cached.payload,
                cached.retrieved_at,
                limit=limit,
                from_cache=True,
            )

        query = urlencode({"query": query_text, "limit": limit, "fmt": "json"})
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._base}/recording?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        hits = _parse_search_hits(payload, timestamp, limit=limit, from_cache=False)
        cache_record = self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload={
                "recordings": [
                    {
                        "id": hit.recording_id,
                        "title": hit.title,
                        "artist-credit": [{"name": hit.artist_credit}],
                        "artist-identities": _artist_identities_payload(hit.artist_identities),
                        "length": hit.duration_ms,
                        "score": round(hit.score * 100),
                        "original-album-hint": hit.original_album_hint,
                        "soundtrack-debut": (
                            None
                            if hit.soundtrack_debut is None
                            else {"date": hit.soundtrack_debut[0], "title": hit.soundtrack_debut[1]}
                        ),
                    }
                    for hit in hits
                ]
            },
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return tuple(
            MusicBrainzSearchHit(
                recording_id=hit.recording_id,
                title=hit.title,
                artist_credit=hit.artist_credit,
                duration_ms=hit.duration_ms,
                score=hit.score,
                retrieved_at=cache_record.retrieved_at,
                from_cache=False,
                artist_identities=hit.artist_identities,
                original_album_hint=hit.original_album_hint,
                soundtrack_debut=hit.soundtrack_debut,
            )
            for hit in hits
        )

    def recording(
        self,
        recording_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> MusicBrainzRecording:
        """Fetch a recording and its release contexts without selecting an edition.

        The dossier holds the recording's complete release chronology. Since 0.7.19 a lookup
        that embeds fewer than 25 releases (MusicBrainz's linked-entity cap), each with its own
        artist credit and release group, is that complete chronology, so the paged release
        browse is skipped; any other lookup is followed by the browse as before. The cached
        dossier is identical either way.
        """
        canonical_id = _canonical_mbid(recording_id)
        # v7 additionally retains stable artist IDs and provider-backed display aliases.
        # v6 guarantees that cached dossiers hold the complete release chronology and
        # retain the release-level artist credit used to reject opaque Various Artists albums.
        # Earlier normalized caches cannot prove that an otherwise generic album title belongs
        # to the recording artist, so they must not keep a corrected proposal stuck on a
        # collection.
        cache_key = f"recording:normalized-v7:{canonical_id}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        if cached is not None:
            return self._selected_evidence(
                _parse_recording(
                    cached.payload,
                    cached.retrieved_at,
                    expected_recording_id=canonical_id,
                    from_cache=True,
                )
            )

        return self._fetch_recording(canonical_id, cache_key, timestamp, is_cancelled=is_cancelled)

    def refresh_sort_name_page(
        self,
        recording_id: str,
        release_id: str,
        *,
        is_cancelled: Callable[[], bool] | None,
    ) -> SortNamePage | None:
        """Read the leading release's saved credits. Only reopen a matching legacy page."""
        if not self._research_fields.sort_names or (is_cancelled and is_cancelled()):
            return None
        canonical_id = _canonical_mbid(recording_id)
        release_id = _canonical_uuid(release_id, label="release ID")
        cache_key = f"recording:normalized-v7:{canonical_id}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        if cached is None:
            return None
        saved = _parse_recording(
            cached.payload,
            cached.retrieved_at,
            expected_recording_id=canonical_id,
            from_cache=True,
        )
        if sum(r.release_id == release_id for r in saved.releases) != 1:
            return None
        if not _missing_release_credits(cached.payload, release_id):
            return SortNamePage(saved)
        try:
            fresh = self._fetch_recording(
                canonical_id,
                cache_key,
                timestamp,
                is_cancelled=is_cancelled,
                required_release=release_id,
            )
        except ProviderHttpError as error:
            if error.failure_kind == "cancelled":
                return None
            return SortNamePage(saved, unavailable=True)
        except (ProviderResponseError, ValueError):
            # A missing edition or an invalid response must not displace the old chronology.
            return SortNamePage(saved)
        return SortNamePage(fresh)

    def _fetch_recording(
        self,
        canonical_id: str,
        cache_key: str,
        timestamp: datetime,
        *,
        is_cancelled: Callable[[], bool] | None,
        required_release: str | None = None,
    ) -> MusicBrainzRecording:
        payload = self._recording_lookup(canonical_id, is_cancelled=is_cancelled)
        recording = _parse_recording(
            payload,
            timestamp,
            expected_recording_id=canonical_id,
            from_cache=False,
        )
        releases = _complete_embedded_releases(payload)
        if releases is None:
            releases = self._browse_recording_releases(
                canonical_id,
                is_cancelled=is_cancelled,
            )
        recording = MusicBrainzRecording(
            recording_id=recording.recording_id,
            title=recording.title,
            artist_credit=recording.artist_credit,
            duration_ms=recording.duration_ms,
            releases=releases,
            retrieved_at=recording.retrieved_at,
            from_cache=False,
            genres=recording.genres,
            artist_identities=recording.artist_identities,
            disambiguation=recording.disambiguation,
        )
        if required_release and sum(r.release_id == required_release for r in releases) != 1:
            raise ProviderResponseError("The refreshed recording lacks the selected release.")
        recording = self._selected_evidence(recording)
        cache_record = self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload=_normalized_cache_payload(
                recording, include_empty_credits=self._research_fields.sort_names
            ),
            retrieved_at=timestamp,
            expires_at=(
                None
                if self._fixed_id_cache_days is None
                else timestamp + timedelta(days=self._fixed_id_cache_days)
            ),
        )
        return MusicBrainzRecording(
            recording_id=recording.recording_id,
            title=recording.title,
            artist_credit=recording.artist_credit,
            duration_ms=recording.duration_ms,
            releases=recording.releases,
            retrieved_at=cache_record.retrieved_at,
            from_cache=False,
            genres=recording.genres,
            artist_identities=recording.artist_identities,
            disambiguation=recording.disambiguation,
        )

    def _selected_evidence(self, recording: MusicBrainzRecording) -> MusicBrainzRecording:
        """An ordinary run retains precisely the original release evidence, even on a cache hit."""
        if self._research_fields.sort_names or not any(
            r.artist_identities for r in recording.releases
        ):
            return recording
        return replace(
            recording,
            releases=tuple(
                replace(release, artist_identities=()) for release in recording.releases
            ),
        )

    def cached_recording(self, recording_id: str) -> MusicBrainzRecording | None:
        """The recording dossier the cache holds, or None; never a request (0.7.34).

        AcoustID identification reads the fingerprint's recordings it did not open (an early stop
        at a high-confidence album, the lookup bound) this way, only to see whether one carries
        the act's earlier album of the song.
        """

        canonical_id = _canonical_mbid(recording_id)
        cached = self._cache.get(
            provider="musicbrainz",
            key=f"recording:normalized-v7:{canonical_id}",
            now=_as_utc(self._now()),
        )
        if cached is None:
            return None
        return self._selected_evidence(
            _parse_recording(
                cached.payload,
                cached.retrieved_at,
                expected_recording_id=canonical_id,
                from_cache=True,
            )
        )

    def _recording_lookup(
        self,
        recording_id: str,
        *,
        is_cancelled: Callable[[], bool] | None,
    ) -> Mapping[str, object]:
        """The recording lookup, embedding its releases' own credits when MusicBrainz allows.

        Should MusicBrainz ever reject that include (HTTP 400), this lookup and every later one
        of this gateway fall back to the pre-0.7.19 include; the browse then supplies the
        release credits, so research is unchanged and costs one extra request once.
        """

        embed_credits = self._lookup_embeds_release_credits
        try:
            return self._http_client.request_json(
                _recording_lookup_request(
                    self._base,
                    recording_id,
                    embed_release_credits=embed_credits,
                    is_cancelled=is_cancelled,
                )
            )
        except ProviderHttpError as error:
            if not embed_credits or error.status != 400:
                raise
            self._lookup_embeds_release_credits = False
        return self._http_client.request_json(
            _recording_lookup_request(
                self._base, recording_id, embed_release_credits=False, is_cancelled=is_cancelled
            )
        )

    def release_ids(
        self,
        release_group_id: str,
        *,
        limit: int = 8,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[str, ...]:
        """Return a bounded set of editions for deep cover-art fallback."""

        canonical_group_id = _canonical_uuid(release_group_id, label="release-group ID")
        if not 1 <= limit <= 8:
            raise ValueError("Artwork release-group lookup limit must be 1-8.")
        cache_key = f"release-group-artwork-editions:v1:{canonical_group_id}:{limit}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        if cached is not None:
            return _parse_cached_release_ids(cached.payload, limit=limit)

        query = urlencode(
            {
                "release-group": canonical_group_id,
                "limit": limit,
                "offset": 0,
                "fmt": "json",
            }
        )
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._base}/release?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        release_ids = _parse_release_id_browse(payload, limit=limit)
        self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload={"release_ids": list(release_ids)},
            retrieved_at=timestamp,
            expires_at=(
                None
                if self._fixed_id_cache_days is None
                else timestamp + timedelta(days=self._fixed_id_cache_days)
            ),
        )
        return release_ids

    def refresh_disc_title_page(
        self,
        release_group_id: str,
        release_id: str,
        *,
        is_cancelled: Callable[[], bool] | None,
    ) -> None:
        """Refresh one older page for this exact release, even after a derived cache hit.

        A stored null title means the provider had no title. Only a missing key identifies
        a page saved before the opt-in. Never browse further to find a missing release.
        """

        if not self._research_fields.disc_titles:
            return
        group = _canonical_uuid(release_group_id, label="release-group ID")
        release = _canonical_uuid(release_id, label="release ID")
        size = self._edition_page_size
        now = _as_utc(self._now())
        # An earlier lookup may have used a different page size. Prefer the current
        # service's page, then map the old position to one bounded page on this service.
        for saved_size in dict.fromkeys((size, _EDITION_PAGE_SIZE, _MIRROR_EDITION_PAGE_SIZE)):
            for offset in range(0, _EDITION_BROWSE_LIMIT, saved_size):
                if is_cancelled is not None and is_cancelled():
                    return
                cached = self._cache.get(
                    provider="musicbrainz",
                    key=_edition_page_key(group, offset, saved_size),
                    now=now,
                )
                if cached is None:
                    continue
                editions = cached.payload.get("releases")
                if not isinstance(editions, list):
                    continue
                for index, item in enumerate(editions[:saved_size]):
                    if not isinstance(item, Mapping) or item.get("id") != release:
                        continue
                    media = item.get("media")
                    if (
                        isinstance(media, list)
                        and len(media) > 1
                        and any(
                            isinstance(medium, Mapping) and "title" not in medium
                            for medium in media
                        )
                    ):
                        self._official_edition_page(
                            group,
                            (offset + index) // size * size,
                            is_cancelled=is_cancelled,
                            refresh_release=release,
                        )
                    return

    def _official_edition_page(
        self,
        canonical_group_id: str,
        offset: int,
        *,
        is_cancelled: Callable[[], bool] | None,
        refresh_release: str | None = None,
    ) -> Mapping[str, object]:
        """One page (25 editions) of a release group's official editions with recordings.

        The original-era tracklist, the earliest editions' tracks and the edition positions all
        browse this same endpoint (0.7.17). Each page is cached once, trimmed to the fields
        those readers use, so the second and third reader of a group make no request; each
        reader still applies its own paging and early stop, so results are unchanged. v2
        (0.7.26) also keeps each track recording's first release date, which the same answer
        already carried; the hits-collection rule reads it.
        """

        size = self._edition_page_size
        cache_key = _edition_page_key(canonical_group_id, offset, size)
        timestamp = _as_utc(self._now())
        if refresh_release is None:
            cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
            if cached is not None and isinstance(cached.payload.get("releases"), list):
                return cached.payload
        query = urlencode(
            {
                "release-group": canonical_group_id,
                "inc": "recordings",
                "status": "official",
                "limit": size,
                "offset": offset,
                "fmt": "json",
            }
        )
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._base}/release?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
                deadline_seconds=self._browse_seconds,
            )
        )
        raw_releases = payload.get("releases")
        if not isinstance(raw_releases, list):
            raise ProviderResponseError("MusicBrainz release-group browse response is invalid.")
        # Reordering can move the release to another page. An optional lookup
        # must never discard the saved track list or start browsing other pages.
        if refresh_release is not None and not any(
            isinstance(item, Mapping) and item.get("id") == refresh_release for item in raw_releases
        ):
            raise ProviderResponseError("The refreshed page no longer includes this release.")
        page = {
            "release-count": payload.get("release-count"),
            "releases": [
                _trimmed_edition(raw_release, disc_titles=self._research_fields.disc_titles)
                for raw_release in raw_releases
            ],
        }
        self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload=page,
            retrieved_at=timestamp,
            expires_at=(
                None
                if self._fixed_id_cache_days is None
                else timestamp + timedelta(days=self._fixed_id_cache_days)
            ),
        )
        return page

    def original_edition_track_titles(
        self,
        release_group_id: str,
        *,
        first_release_year: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[str, ...]:
        """Track titles of the album's original-era editions (first-release year and the next).

        A remaster is often its own recording linked only to a reissue, so the recording's links
        cannot show whether the song was on the original album; the original edition's own
        tracklist can. Pages through at most 100 editions; an empty result proves nothing.
        """

        canonical_group_id = _canonical_uuid(release_group_id, label="release-group ID")
        cache_key = f"release-group-original-tracklist:v1:{canonical_group_id}:{first_release_year}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        if cached is not None:
            cached_titles = cached.payload.get("titles")
            if not isinstance(cached_titles, list) or not all(
                isinstance(title, str) for title in cached_titles
            ):
                raise ProviderResponseError("Cached MusicBrainz original tracklist is invalid.")
            return tuple(cached_titles)
        titles: list[str] = []
        for offset in range(0, _EDITION_BROWSE_LIMIT, self._edition_page_size):
            payload = self._official_edition_page(
                canonical_group_id, offset, is_cancelled=is_cancelled
            )
            raw_releases = payload.get("releases")
            if not isinstance(raw_releases, list):
                raise ProviderResponseError("MusicBrainz release-group browse response is invalid.")
            for raw_release in raw_releases:
                if not isinstance(raw_release, Mapping):
                    continue
                date = raw_release.get("date")
                year = int(date[:4]) if isinstance(date, str) and date[:4].isdigit() else None
                if year is None or year > first_release_year + 1:
                    continue
                for medium in raw_release.get("media") or ():
                    if not isinstance(medium, Mapping):
                        continue
                    for track in medium.get("tracks") or ():
                        title = track.get("title") if isinstance(track, Mapping) else None
                        if isinstance(title, str) and title.strip() and title not in titles:
                            titles.append(title)
            total = payload.get("release-count")
            if titles or not isinstance(total, int) or offset + self._edition_page_size >= total:
                break
        self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload={"titles": titles[:400]},
            retrieved_at=timestamp,
            expires_at=(
                None
                if self._fixed_id_cache_days is None
                else timestamp + timedelta(days=self._fixed_id_cache_days)
            ),
        )
        return tuple(titles[:400])

    def earliest_edition_tracks(
        self,
        release_group_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[int | None, tuple[tuple[str, str, int | None], ...]]:
        """(first year, tracks) of a release group's earliest-dated editions.

        Each track is (title, recording ID, length ms). Heavily compiled old hits have dozens
        of compilation copies of their recording in search results; the original single's
        own tracklist names the recording that the single actually carried. Only editions
        dated in the first year or the next are read.
        """

        canonical_group_id = _canonical_uuid(release_group_id, label="release-group ID")
        cache_key = f"release-group-earliest-tracks:v1:{canonical_group_id}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        if cached is not None:
            raw_tracks = cached.payload.get("tracks")
            first_year = cached.payload.get("first_year")
            if not isinstance(raw_tracks, list) or not (
                first_year is None or isinstance(first_year, int)
            ):
                raise ProviderResponseError("Cached MusicBrainz edition tracks are invalid.")
            return first_year, tuple(
                (str(item[0]), str(item[1]), item[2] if isinstance(item[2], int) else None)
                for item in raw_tracks
                if isinstance(item, list) and len(item) == 3
            )
        dated: list[tuple[int, list[tuple[str, str, int | None]]]] = []
        for offset in range(0, _EDITION_BROWSE_LIMIT, self._edition_page_size):
            payload = self._official_edition_page(
                canonical_group_id, offset, is_cancelled=is_cancelled
            )
            raw_releases = payload.get("releases")
            if not isinstance(raw_releases, list):
                raise ProviderResponseError("MusicBrainz release-group browse response is invalid.")
            for raw_release in raw_releases:
                if not isinstance(raw_release, Mapping):
                    continue
                date = raw_release.get("date")
                year = int(date[:4]) if isinstance(date, str) and date[:4].isdigit() else None
                if year is None:
                    continue
                tracks: list[tuple[str, str, int | None]] = []
                for medium in raw_release.get("media") or ():
                    if not isinstance(medium, Mapping):
                        continue
                    for track in medium.get("tracks") or ():
                        if not isinstance(track, Mapping):
                            continue
                        recording = track.get("recording")
                        recording_id = (
                            recording.get("id") if isinstance(recording, Mapping) else None
                        )
                        title = track.get("title")
                        length = track.get("length")
                        if isinstance(recording, Mapping) and not isinstance(length, int):
                            length = recording.get("length")
                        if (
                            isinstance(title, str)
                            and title.strip()
                            and isinstance(recording_id, str)
                        ):
                            tracks.append(
                                (
                                    title,
                                    _canonical_uuid(recording_id, label="recording ID"),
                                    length if isinstance(length, int) else None,
                                )
                            )
                if tracks:
                    dated.append((year, tracks))
            total = payload.get("release-count")
            if not isinstance(total, int) or offset + self._edition_page_size >= total:
                break
        first_year = min((year for year, _tracks in dated), default=None)
        selected: list[tuple[str, str, int | None]] = []
        for year, tracks in sorted(dated, key=lambda item: item[0]):
            if first_year is None or year > first_year + 1:
                continue
            for track in tracks:
                if track not in selected:
                    selected.append(track)
        self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload={"first_year": first_year, "tracks": [list(item) for item in selected[:200]]},
            retrieved_at=timestamp,
            expires_at=(
                None
                if self._fixed_id_cache_days is None
                else timestamp + timedelta(days=self._fixed_id_cache_days)
            ),
        )
        return first_year, tuple(selected[:200])

    def release_group_official_first_release_date(
        self,
        release_group_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> str | None:
        """The date of a release group's earliest official release, or None (0.7.32).

        MusicBrainz's release-group first release date counts every release of the group, a
        promotional sampler, a bootleg or a pseudo-release too: Ne-Yo's "In My Own Words"
        (e197ccf5) is dated "2005" by its promotional "Album Sampler" (fdaae815), while every
        official edition came out on 2006-02-27 or later. This reads the official-editions pages
        the tracklist readers share (``_official_edition_page``), so a group research has already
        read costs no request, and counts every official release, with or without a tracklist.
        Dates compare at the precision both share: a year-only date comes after the dated
        releases of its year. None when the group has more than 100 official releases (the
        browse may have missed the earliest) or no dated one.
        """

        canonical_group_id = _canonical_uuid(release_group_id, label="release-group ID")
        cache_key = f"release-group-official-first-date:v1:{canonical_group_id}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        if cached is not None:
            return _optional_release_date(
                cached.payload.get("date"), label="cached official first release date"
            )
        dates: list[str] = []
        complete = False
        for offset in range(0, _EDITION_BROWSE_LIMIT, self._edition_page_size):
            payload = self._official_edition_page(
                canonical_group_id, offset, is_cancelled=is_cancelled
            )
            raw_releases = payload.get("releases")
            if not isinstance(raw_releases, list):
                raise ProviderResponseError("MusicBrainz release-group browse response is invalid.")
            for raw_release in raw_releases:
                if not isinstance(raw_release, Mapping):
                    continue
                try:
                    release_date = _optional_release_date(
                        raw_release.get("date"), label="release date"
                    )
                except ProviderResponseError:
                    continue
                if release_date is not None:
                    dates.append(release_date)
            total = payload.get("release-count")
            if not isinstance(total, int) or offset + self._edition_page_size >= total:
                complete = True
                break
        first = min(dates, key=_release_date_order) if complete and dates else None
        self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload={"date": first},
            retrieved_at=timestamp,
            expires_at=(
                None
                if self._fixed_id_cache_days is None
                else timestamp + timedelta(days=self._fixed_id_cache_days)
            ),
        )
        return first

    def release_group_genres(
        self,
        release_group_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[str, ...]:
        """A release group's genres, most voted first (0.8.21: the genre repair's
        MusicBrainz source when a file's recording has none). Cached like other fixed-id
        lookups."""

        canonical_group_id = _canonical_uuid(release_group_id, label="release-group ID")
        cache_key = f"release-group-genres:v1:{canonical_group_id}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        stored = None if cached is None else cached.payload.get("genres")
        if isinstance(stored, list):
            return tuple(str(name) for name in stored if isinstance(name, str))
        query = urlencode({"inc": "genres", "fmt": "json"})
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._base}/release-group/{canonical_group_id}?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        raw = payload.get("genres")
        ranked: list[tuple[int, str]] = []
        if isinstance(raw, list):
            for item in raw[:100]:
                if not isinstance(item, Mapping):
                    continue
                name = item.get("name")
                count = item.get("count")
                if isinstance(name, str) and name.strip() and len(name) <= 100:
                    ranked.append((count if isinstance(count, int) else 0, name.strip()))
        genres = tuple(name for _count, name in sorted(ranked, key=lambda pair: -pair[0]))
        self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload={"genres": list(genres)},
            retrieved_at=timestamp,
            expires_at=(
                None
                if self._fixed_id_cache_days is None
                else timestamp + timedelta(days=self._fixed_id_cache_days)
            ),
        )
        return genres

    def release_group_editions(
        self,
        release_group_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[MusicBrainzEdition, ...]:
        """Official editions of a release group with disc/track positions (at most 100).

        Used for the written track and disc numbers of an album change and to tell an original
        album track from a bonus track that only some first-year editions carry (Prong
        "Corpus Delecti" on the European Cleansing). Cached like the other tracklist reads.
        v2 (0.7.26) keeps each track recording's first release date (the hits-collection rule).
        """

        canonical_group_id = _canonical_uuid(release_group_id, label="release-group ID")
        cache_key = f"release-group-editions:v2:{canonical_group_id}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        if cached is not None:
            raw = cached.payload.get("editions")
            if not isinstance(raw, list):
                raise ProviderResponseError("Cached MusicBrainz editions are invalid.")
            return tuple(_edition_from_cache(item) for item in raw if isinstance(item, Mapping))
        editions: list[MusicBrainzEdition] = []
        for offset in range(0, _EDITION_BROWSE_LIMIT, self._edition_page_size):
            payload = self._official_edition_page(
                canonical_group_id, offset, is_cancelled=is_cancelled
            )
            raw_releases = payload.get("releases")
            if not isinstance(raw_releases, list):
                raise ProviderResponseError("MusicBrainz release-group browse response is invalid.")
            for raw_release in raw_releases:
                edition = _parse_edition(raw_release)
                if edition is not None:
                    editions.append(edition)
            total = payload.get("release-count")
            if not isinstance(total, int) or offset + self._edition_page_size >= total:
                break
        self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload={"editions": [_edition_to_cache(edition) for edition in editions]},
            retrieved_at=timestamp,
            expires_at=(
                None
                if self._fixed_id_cache_days is None
                else timestamp + timedelta(days=self._fixed_id_cache_days)
            ),
        )
        return tuple(editions)

    def artist_singles(
        self,
        artist_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[tuple[str, str], ...]:
        """(title, first release date) of an act's own dated Single release groups (0.7.26).

        One browse of the artist's Single release groups, at most _ARTIST_SINGLE_PAGES pages of
        100, cached per artist. A single with a secondary type (a live or remix single) or no
        date is left out. The hits-collection rule compares an album's tracks with them: an LP
        whose tracks the act released as singles years before collects them (Fats Domino
        Swings, 1959). An empty answer proves nothing.
        """

        canonical_id = _canonical_uuid(artist_id, label="artist ID")
        cache_key = f"artist-single-release-groups:v1:{canonical_id}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        if cached is not None:
            raw_singles = cached.payload.get("singles")
            if not isinstance(raw_singles, list):
                raise ProviderResponseError("Cached MusicBrainz artist singles are invalid.")
            return tuple(
                (item[0], item[1])
                for item in raw_singles
                if isinstance(item, list)
                and len(item) == 2
                and isinstance(item[0], str)
                and isinstance(item[1], str)
            )
        singles: list[tuple[str, str]] = []
        for page in range(_ARTIST_SINGLE_PAGES):
            offset = page * _ARTIST_SINGLE_PAGE_SIZE
            query = urlencode(
                {
                    "artist": canonical_id,
                    "type": "single",
                    "limit": _ARTIST_SINGLE_PAGE_SIZE,
                    "offset": offset,
                    "fmt": "json",
                }
            )
            payload = self._http_client.request_json(
                HttpRequest(
                    method="GET",
                    url=f"{self._base}/release-group?{query}",
                    headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                    body=None,
                    timeout=20,
                    is_cancelled=is_cancelled,
                    deadline_seconds=self._browse_seconds,
                )
            )
            raw_groups = payload.get("release-groups")
            if not isinstance(raw_groups, list):
                raise ProviderResponseError("MusicBrainz artist release-group browse is invalid.")
            for raw_group in raw_groups:
                single = _dated_own_single(raw_group)
                if single is not None and single not in singles:
                    singles.append(single)
            total = payload.get("release-group-count")
            if (
                not isinstance(total, int)
                or offset + _ARTIST_SINGLE_PAGE_SIZE >= total
                or len(raw_groups) < _ARTIST_SINGLE_PAGE_SIZE
            ):
                break
        self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload={"singles": [list(item) for item in singles]},
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return tuple(singles)

    def _release_group_search(
        self,
        query_text: str,
        limit: int,
        *,
        is_cancelled: Callable[[], bool] | None,
    ) -> Mapping[str, object]:
        """A release-group search answer shared by the song, album and artwork lookups.

        The single/EP song search (both of its matching modes), the original-album
        classification and the artwork album bridge send the same ``releasegroup:"..." AND
        artist:"..."`` query, often for the same text (a song-titled single, then its album
        check, then its cover). Their parsed results are cached separately, but the search
        answer itself is cached once (0.7.17), trimmed to the fields they read. A cached answer
        serves any smaller limit (its top results), and every limit when it was not full. The
        search and every reader ignore letter case, so catalogs' different capitalizations of
        one album share the answer.
        """

        identity = hashlib.sha256(" ".join(query_text.lower().split()).encode()).hexdigest()
        cache_key = f"release-group-search-answer:v1:{identity}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        if cached is not None:
            docs = cached.payload.get("release-groups")
            fetched = cached.payload.get("limit")
            if (
                isinstance(docs, list)
                and isinstance(fetched, int)
                and not isinstance(fetched, bool)
                and (fetched >= limit or len(docs) < fetched)
            ):
                return {"release-groups": docs[:limit]}
        query = urlencode({"query": query_text, "limit": limit, "fmt": "json"})
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._base}/release-group?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        raw_groups = payload.get("release-groups")
        if raw_groups is None:
            raw_groups = []
        if not isinstance(raw_groups, list) or len(raw_groups) > limit:
            raise ProviderResponseError("MusicBrainz release-group search results are invalid.")
        docs = [_trimmed_release_group(raw_group) for raw_group in raw_groups]
        self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload={"limit": limit, "release-groups": docs},
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return {"release-groups": docs}

    def search_release_group_ids(
        self,
        *,
        artist: str,
        album: str,
        limit: int = 3,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[str, ...]:
        """Resolve an exact artist/album cue to bounded non-collection release groups.

        Artwork discovery uses this bridge when another catalog established the album name but
        did not provide a MusicBrainz identity. Results must independently match both supplied
        cues; a loose search result can therefore never redirect artwork to a compilation.
        """

        clean_artist = _required_bounded_text(artist, label="artwork artist", max_length=500)
        clean_album = _required_bounded_text(album, label="artwork album", max_length=500)
        if not 1 <= limit <= _MAX_RELEASE_GROUP_SEARCH_RESULTS:
            raise ValueError(
                "MusicBrainz artwork album search limit must be "
                f"1-{_MAX_RELEASE_GROUP_SEARCH_RESULTS}."
            )
        query_artist = _catalog_artist_query(clean_artist)
        query_text = (
            f'releasegroup:"{_lucene_phrase(clean_album)}" AND '
            f'artist:"{_lucene_phrase(query_artist)}"'
        )
        cache_identity = hashlib.sha256(f"{query_text}\0{limit}".encode()).hexdigest()
        cache_key = f"release-group-artwork-search:v2:{cache_identity}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        if cached is not None:
            return _parse_cached_release_group_ids(cached.payload, limit=limit)

        payload = self._release_group_search(query_text, limit, is_cancelled=is_cancelled)
        release_group_ids = _parse_exact_release_group_search(
            payload,
            artist=clean_artist,
            album=clean_album,
            limit=limit,
        )
        self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload={"release_group_ids": list(release_group_ids)},
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return release_group_ids

    def search_album_release_groups(
        self,
        *,
        album: str,
        artist: str | None = None,
        limit: int = _MAX_RELEASE_GROUP_SEARCH_RESULTS,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[MusicBrainzAlbumSearchHit, ...]:
        """Release groups whose title contains ``album`` (by ``artist``, when given) (0.7.30).

        The artwork search for a reviewer-supplied album reads them and matches the title and act
        itself; nothing is filtered here. Example: "Page & Plant" never matches the phrase of
        MusicBrainz's credit "Jimmy Page & Robert Plant", so the caller searches the album title
        alone next. The answer is the shared release-group search answer (cached once).
        Typographic apostrophes (U+2019 in the reviewer's "He Ain't Heavy, He's My Brother") are
        searched as ASCII ones.
        """

        clean_album = _required_bounded_text(album, label="artwork album", max_length=500)
        maximum = (
            _MAX_RELEASE_GROUP_SEARCH_RESULTS
            if artist is not None
            else _MAX_SONG_RELEASE_GROUP_RESULTS
        )
        if not 1 <= limit <= maximum:
            raise ValueError(f"MusicBrainz album search limit must be 1-{maximum}.")
        query_text = f'releasegroup:"{_lucene_phrase(ascii_quotes(clean_album))}"'
        if artist is not None:
            clean_artist = _required_bounded_text(artist, label="artwork artist", max_length=500)
            query_artist = _catalog_artist_query(ascii_quotes(clean_artist))
            query_text += f' AND artist:"{_lucene_phrase(query_artist)}"'
        payload = self._release_group_search(query_text, limit, is_cancelled=is_cancelled)
        raw_groups = payload.get("release-groups")
        if raw_groups is None:
            raw_groups = []
        if not isinstance(raw_groups, list) or len(raw_groups) > limit:
            raise ProviderResponseError("MusicBrainz album search results are invalid.")
        hits: list[MusicBrainzAlbumSearchHit] = []
        for raw_group in raw_groups:
            if not isinstance(raw_group, Mapping):
                raise ProviderResponseError("MusicBrainz album search result is invalid.")
            raw_id = raw_group.get("id")
            if not isinstance(raw_id, str):
                raise ProviderResponseError("MusicBrainz album search result lacks an ID.")
            group_id = _canonical_uuid(raw_id, label="release-group ID")
            if any(hit.release_group_id == group_id for hit in hits):
                continue
            hits.append(
                MusicBrainzAlbumSearchHit(
                    release_group_id=group_id,
                    title=_required_bounded_text(
                        raw_group.get("title"), label="release-group title", max_length=500
                    ),
                    artist_credit=_artist_credit(raw_group.get("artist-credit")),
                    first_release_date=_optional_release_date(
                        raw_group.get("first-release-date"),
                        label="release-group first release date",
                    ),
                    primary_type=_bounded_optional_text(
                        raw_group.get("primary-type"),
                        label="release-group primary type",
                        max_length=64,
                    ),
                    secondary_types=_secondary_types(raw_group.get("secondary-types")),
                )
            )
        return tuple(hits)

    def release_group_dated_releases(
        self,
        release_group_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[MusicBrainzDatedRelease, ...]:
        """A release group's official releases with date, title and CAA front flag (0.7.30).

        One browse of at most 100 releases without recordings. Example: the browse that deep
        artwork search reads returned The Kings' "The Kings Are Here" group as the 2000 "and
        More" CD, an undated US CD, then the 1980 Canadian LP, and the first two filled the
        cover slots; the dates tell the original edition, and the "cover-art-archive" flag tells
        whether the Cover Art Archive holds its front, so no lookup is spent on an edition
        without one.
        """

        canonical_group_id = _canonical_uuid(release_group_id, label="release-group ID")
        cache_key = f"release-group-dated-releases:v1:{canonical_group_id}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        if cached is not None:
            return _parse_dated_releases(cached.payload)
        query = urlencode(
            {
                "release-group": canonical_group_id,
                "status": "official",
                "limit": 100,
                "offset": 0,
                "fmt": "json",
            }
        )
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._base}/release?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        raw_releases = payload.get("releases")
        if not isinstance(raw_releases, list) or len(raw_releases) > 100:
            raise ProviderResponseError("MusicBrainz release-group browse response is invalid.")
        trimmed: list[dict[str, object]] = []
        for raw_release in raw_releases:
            if not isinstance(raw_release, Mapping):
                continue
            artwork = raw_release.get("cover-art-archive")
            front = artwork.get("front") if isinstance(artwork, Mapping) else None
            trimmed.append(
                {
                    "id": raw_release.get("id"),
                    "title": raw_release.get("title"),
                    "date": raw_release.get("date"),
                    "country": raw_release.get("country"),
                    "front": front if isinstance(front, bool) else None,
                }
            )
        page = {"releases": trimmed}
        releases = _parse_dated_releases(page)
        self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload=page,
            retrieved_at=timestamp,
            expires_at=(
                None
                if self._fixed_id_cache_days is None
                else timestamp + timedelta(days=self._fixed_id_cache_days)
            ),
        )
        return releases

    def search_original_album_release_groups(
        self,
        *,
        artist: str,
        album: str,
        limit: int = 3,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[MusicBrainzReleaseGroupClassification, ...]:
        """Classify an exact artist/album cue as an original primary album.

        This is deliberately separate from the artwork bridge above. Artwork lookup may be
        valid for a selected Single or EP, while unattended album correction must require a
        primary Album release group with no compilation, interview, soundtrack, live, mix,
        or remix type.
        Both positive and negative classifications are cached by exact normalized identity.
        """

        clean_artist = _required_bounded_text(artist, label="classification artist", max_length=500)
        clean_album = _required_bounded_text(album, label="classification album", max_length=500)
        if not 1 <= limit <= _MAX_RELEASE_GROUP_SEARCH_RESULTS:
            raise ValueError(
                "MusicBrainz original-album classification limit must be "
                f"1-{_MAX_RELEASE_GROUP_SEARCH_RESULTS}."
            )
        query_artist = _catalog_artist_query(clean_artist)
        query_text = (
            f'releasegroup:"{_lucene_phrase(clean_album)}" AND '
            f'artist:"{_lucene_phrase(query_artist)}"'
        )
        cache_identity = hashlib.sha256(f"{query_text}\0{limit}".encode()).hexdigest()
        cache_key = f"release-group-original-album-classification:v2:{cache_identity}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        if cached is not None:
            return _parse_cached_original_album_release_groups(
                cached.payload,
                retrieved_at=cached.retrieved_at,
                limit=limit,
            )

        payload = self._release_group_search(query_text, limit, is_cancelled=is_cancelled)
        release_groups = _parse_original_album_release_group_search(
            payload,
            artist=clean_artist,
            album=clean_album,
            limit=limit,
            retrieved_at=timestamp,
            from_cache=False,
        )
        cache_record = self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload={
                "release_groups": [
                    {
                        "release_group_id": item.release_group_id,
                        "title": item.title,
                        "artist_credit": item.artist_credit,
                        "first_release_date": item.first_release_date,
                        "primary_type": item.primary_type,
                        "secondary_types": list(item.secondary_types),
                    }
                    for item in release_groups
                ]
            },
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return tuple(
            MusicBrainzReleaseGroupClassification(
                release_group_id=item.release_group_id,
                title=item.title,
                artist_credit=item.artist_credit,
                first_release_date=item.first_release_date,
                primary_type=item.primary_type,
                secondary_types=item.secondary_types,
                retrieved_at=cache_record.retrieved_at,
                from_cache=False,
            )
            for item in release_groups
        )

    def search_single_release_group_ids(
        self,
        *,
        artist: str,
        title: str,
        limit: int = 10,
        is_cancelled: Callable[[], bool] | None = None,
        any_side: bool = False,
    ) -> tuple[str, ...]:
        """Resolve a song title to an artist-owned Single/EP release group.

        ``any_side`` also accepts the song as either side of a two-sided single title and an
        artist credit that adds a featured name ("The Four Aces feat. Al Alberts", 'The Gang
        That Sang "Heart of My Heart" / Stranger in Paradise'). Callers using it must confirm
        the song and its length on the single's own tracklist.
        """

        clean_artist = _required_bounded_text(artist, label="release artist", max_length=500)
        clean_title = _required_bounded_text(title, label="release title", max_length=500)
        if not 1 <= limit <= _MAX_SONG_RELEASE_GROUP_RESULTS:
            raise ValueError(
                "MusicBrainz song release search limit must be "
                f"1-{_MAX_SONG_RELEASE_GROUP_RESULTS}."
            )
        query_text = (
            f'releasegroup:"{_lucene_phrase(clean_title)}" AND '
            f'artist:"{_lucene_phrase(clean_artist)}"'
        )
        cache_identity = hashlib.sha256(f"{query_text}\0{limit}".encode()).hexdigest()
        cache_key = f"release-group-song-search:v1:{cache_identity}" + (
            ":any-side" if any_side else ""
        )
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="musicbrainz", key=cache_key, now=timestamp)
        if cached is not None:
            return _parse_cached_release_group_ids(cached.payload, limit=limit)

        payload = self._release_group_search(query_text, limit, is_cancelled=is_cancelled)
        release_group_ids = _parse_song_release_group_search(
            payload,
            artist=clean_artist,
            title=clean_title,
            limit=limit,
            any_side=any_side,
        )
        self._cache.upsert(
            provider="musicbrainz",
            key=cache_key,
            payload={"release_group_ids": list(release_group_ids)},
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return release_group_ids

    def _browse_recording_releases(
        self,
        recording_id: str,
        *,
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[MusicBrainzRelease, ...]:
        """Browse the complete bounded release chronology for one recording.

        MusicBrainz entity lookups cap linked entities, so the recording lookup alone is not a
        reliable source for an original-album decision. Browse requests are explicitly paged.
        """

        releases: dict[str, MusicBrainzRelease] = {}
        offset = 0
        while offset < _MAX_RELEASES_PER_RECORDING:
            limit = min(_RELEASE_PAGE_SIZE, _MAX_RELEASES_PER_RECORDING - offset)
            query = urlencode(
                {
                    "recording": recording_id,
                    "inc": "release-groups+artist-credits",
                    "limit": limit,
                    "offset": offset,
                    "fmt": "json",
                }
            )
            payload = self._http_client.request_json(
                HttpRequest(
                    method="GET",
                    url=f"{self._base}/release?{query}",
                    headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                    body=None,
                    timeout=20,
                    is_cancelled=is_cancelled,
                    deadline_seconds=self._browse_seconds,
                )
            )
            raw_releases = payload.get("releases")
            if raw_releases is None:
                raw_releases = []
            if not isinstance(raw_releases, list):
                raise ProviderResponseError("MusicBrainz release browse response is invalid.")
            if len(raw_releases) > limit:
                raise ProviderResponseError("MusicBrainz release browse exceeded its page limit.")
            for raw_release in raw_releases:
                parsed = _parse_release(raw_release)
                releases[parsed.release_id] = parsed

            raw_count = payload.get("release-count")
            if raw_count is not None and (
                isinstance(raw_count, bool) or not isinstance(raw_count, int) or raw_count < 0
            ):
                raise ProviderResponseError("MusicBrainz release count is invalid.")
            offset += len(raw_releases)
            if not raw_releases or len(raw_releases) < limit:
                break
            if isinstance(raw_count, int) and offset >= raw_count:
                break

        return _release_chronology(releases.values())


def _recording_lookup_request(
    base: str,
    recording_id: str,
    *,
    embed_release_credits: bool,
    is_cancelled: Callable[[], bool] | None,
) -> HttpRequest:
    query = urlencode(
        {
            "inc": (
                _RECORDING_LOOKUP_INC if embed_release_credits else _LEGACY_RECORDING_LOOKUP_INC
            ),
            "fmt": "json",
        }
    )
    return HttpRequest(
        method="GET",
        url=f"{base}/recording/{recording_id}?{query}",
        headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
        body=None,
        timeout=20,
        is_cancelled=is_cancelled,
    )


def _complete_embedded_releases(
    payload: Mapping[str, object],
) -> tuple[MusicBrainzRelease, ...] | None:
    """The lookup's embedded releases when they are the recording's whole chronology (0.7.19).

    A lookup embeds at most 25 linked releases, so fewer than 25 is the complete list; the
    browse would return the same releases. Each must also carry what the browse supplies: its
    own release-level artist credit (``inc=artist-credits``; it rejects opaque Various Artists
    albums) and its release group. Otherwise None, and the caller browses as before.
    """

    raw_releases = payload.get("releases")
    if not isinstance(raw_releases, list) or len(raw_releases) >= _LOOKUP_LINKED_RELEASE_LIMIT:
        return None
    for raw_release in raw_releases:
        if not isinstance(raw_release, Mapping):
            return None
        credit = raw_release.get("artist-credit")
        group = raw_release.get("release-group")
        if (
            not isinstance(credit, list)
            or not credit
            or not isinstance(group, Mapping)
            or not isinstance(group.get("id"), str)
        ):
            return None
    releases: dict[str, MusicBrainzRelease] = {}
    for raw_release in raw_releases:
        parsed = _parse_release(raw_release)
        if parsed.artist_credit is None:
            return None
        releases[parsed.release_id] = parsed
    return _release_chronology(releases.values())


def _release_chronology(releases: Iterable[MusicBrainzRelease]) -> tuple[MusicBrainzRelease, ...]:
    """Releases in dossier order: album-group first release, then release date, title, ID."""

    return tuple(
        sorted(
            releases,
            key=lambda release: (
                release.release_group_first_release_date or "9999",
                release.date or "9999",
                release.title.casefold(),
                release.release_id,
            ),
        )
    )


def _trimmed_release_group(raw_group: object) -> object:
    """Keep only the release-group search fields the readers use; values stay unparsed."""

    if not isinstance(raw_group, Mapping):
        return None
    return {
        "id": raw_group.get("id"),
        "title": raw_group.get("title"),
        "primary-type": raw_group.get("primary-type"),
        "secondary-types": raw_group.get("secondary-types"),
        "first-release-date": raw_group.get("first-release-date"),
        "artist-credit": _trimmed_artist_credit(raw_group.get("artist-credit")),
    }


def _trimmed_artist_credit(raw_credit: object) -> object:
    if not isinstance(raw_credit, list):
        return raw_credit
    trimmed: list[object] = []
    for item in raw_credit:
        if not isinstance(item, Mapping):
            trimmed.append(None)
            continue
        artist = item.get("artist")
        trimmed.append(
            {
                "name": item.get("name"),
                "joinphrase": item.get("joinphrase"),
                "artist": {
                    "id": artist.get("id"),
                    "name": artist.get("name"),
                    "sort-name": artist.get("sort-name"),
                }
                if isinstance(artist, Mapping)
                else artist,
            }
        )
    return trimmed


def _edition_page_key(group_id: str, offset: int, size: int) -> str:
    return (
        f"release-group-official-editions-page:v2:{group_id}:{offset}"
        if size == _EDITION_PAGE_SIZE
        else f"release-group-official-editions-page:v3-{size}:{group_id}:{offset}"
    )


def official_edition_page_keys(group_id: str) -> tuple[str, ...]:
    """The pages existing research may have saved, whether from the mirror or public site."""

    return tuple(
        _edition_page_key(group_id, offset, size)
        for size in (_EDITION_PAGE_SIZE, _MIRROR_EDITION_PAGE_SIZE)
        for offset in range(0, _EDITION_BROWSE_LIMIT, size)
    )


def _trimmed_edition(raw_release: object, *, disc_titles: bool = False) -> object:
    """Keep only the edition fields the release-group readers use; values stay unparsed."""

    if not isinstance(raw_release, Mapping):
        return None
    media = raw_release.get("media")
    return {
        "id": raw_release.get("id"),
        **(
            {
                "title": raw_release.get("title"),
                **{k: raw_release[k] for k in ("track-count", "media-count") if k in raw_release},
            }
            if disc_titles
            else {}
        ),
        "date": raw_release.get("date"),
        "country": raw_release.get("country"),
        "media": [_trimmed_medium(medium, disc_titles=disc_titles) for medium in media]
        if isinstance(media, list)
        else media,
    }


def _trimmed_medium(medium: object, *, disc_titles: bool) -> object:
    if not isinstance(medium, Mapping):
        return None
    tracks = medium.get("tracks")
    return {
        "position": medium.get("position"),
        **({"title": medium.get("title")} if disc_titles else {}),
        **(
            {"track-offset": medium["track-offset"]}
            if disc_titles and "track-offset" in medium
            else {}
        ),
        "track-count": medium.get("track-count"),
        "tracks": [_trimmed_track(track) for track in tracks]
        if isinstance(tracks, list)
        else tracks,
    }


def _trimmed_track(track: object) -> object:
    if not isinstance(track, Mapping):
        return None
    recording = track.get("recording")
    return {
        "title": track.get("title"),
        "position": track.get("position"),
        "length": track.get("length"),
        "recording": {
            "id": recording.get("id"),
            "length": recording.get("length"),
            # 0.7.26 (page v2): when the recording was first released, on any release.
            "first-release-date": recording.get("first-release-date"),
        }
        if isinstance(recording, Mapping)
        else recording,
    }


def _dated_own_single(raw_group: object) -> tuple[str, str] | None:
    """(title, first release date) of a browsed Single release group, if it is a plain one."""

    if not isinstance(raw_group, Mapping):
        return None
    title = raw_group.get("title")
    date = raw_group.get("first-release-date")
    primary = raw_group.get("primary-type")
    secondary = raw_group.get("secondary-types")
    if (
        not isinstance(title, str)
        or not title.strip()
        or not isinstance(date, str)
        or not date[:4].isdigit()
        or not isinstance(primary, str)
        or primary.casefold() != "single"
        or (isinstance(secondary, list) and secondary)
    ):
        return None
    return title, date


def _missing_release_credits(payload: Mapping[str, object], release_id: str) -> bool:
    """Only reopen the requested recording. Empty credits on a fresh page stay cached."""
    releases = payload.get("releases")
    if not isinstance(releases, list):
        return False
    for release in releases:
        if isinstance(release, Mapping) and release.get("id") == release_id:
            identities = release.get("artist-identities")
            if not isinstance(identities, list) or any(
                isinstance(identity, Mapping) and "canonical_name" not in identity
                for identity in identities
            ):
                return True
    return False


def _normalized_cache_payload(
    recording: MusicBrainzRecording, *, include_empty_credits: bool = False
) -> dict[str, object]:
    releases: list[dict[str, object]] = []
    for release in recording.releases:
        releases.append(
            {
                "id": release.release_id,
                "title": release.title,
                "date": release.date,
                "country": release.country,
                "status": release.status,
                "release-group": {
                    "id": release.release_group_id,
                    "title": release.release_group_title,
                    "first-release-date": release.release_group_first_release_date,
                    "primary-type": release.primary_type,
                    "secondary-types": list(release.secondary_types),
                },
                "artist-credit": (
                    [] if release.artist_credit is None else [{"name": release.artist_credit}]
                ),
                **(
                    {"artist-identities": release.artist_evidence()}
                    if release.artist_identities or include_empty_credits
                    else {}
                ),
                **(
                    {}
                    if release.disambiguation is None
                    else {"disambiguation": release.disambiguation}
                ),
                # 0.7.73: the credit's names, for the soundtrack credit rules (f, h, i).
                **(
                    {}
                    if release.artist_credit_names is None
                    else {"artist-credit-names": list(release.artist_credit_names)}
                ),
            }
        )
    return {
        "id": recording.recording_id,
        "title": recording.title,
        "length": recording.duration_ms,
        "artist-credit": [{"name": recording.artist_credit}],
        "artist-identities": _artist_identities_payload(recording.artist_identities),
        "releases": releases,
        "genres": [{"name": genre, "count": 1} for genre in recording.genres],
        **(
            {} if recording.disambiguation is None else {"disambiguation": recording.disambiguation}
        ),
    }


def musicbrainz_web_service_base(mirror_url: str | None) -> str:
    """The web service base for a mirror's URL (0.7.78), or musicbrainz.org's.

    ``mirror_url`` is the mirror's root (``http://localhost:5000``) or its web service
    (``.../ws/2``); either way the base ends with ``/ws/2``.
    """

    if not mirror_url:
        return _MUSICBRAINZ_BASE
    base = mirror_url.strip().rstrip("/")
    return base if base.endswith("/ws/2") else f"{base}/ws/2"


def _parse_release_id_browse(payload: Mapping[str, object], *, limit: int) -> tuple[str, ...]:
    raw_releases = payload.get("releases")
    if not isinstance(raw_releases, list) or len(raw_releases) > limit:
        raise ProviderResponseError("MusicBrainz release-group browse response is invalid.")
    release_ids: list[str] = []
    for raw_release in raw_releases:
        if not isinstance(raw_release, Mapping) or not isinstance(raw_release.get("id"), str):
            raise ProviderResponseError("MusicBrainz release-group edition is invalid.")
        release_id = _canonical_mbid(raw_release["id"])
        if release_id not in release_ids:
            release_ids.append(release_id)
    return tuple(release_ids)


def _parse_cached_release_ids(payload: Mapping[str, object], *, limit: int) -> tuple[str, ...]:
    raw_ids = payload.get("release_ids")
    if not isinstance(raw_ids, list) or len(raw_ids) > limit:
        raise ProviderResponseError("Cached MusicBrainz release-group editions are invalid.")
    release_ids: list[str] = []
    for raw_id in raw_ids:
        if not isinstance(raw_id, str):
            raise ProviderResponseError("Cached MusicBrainz release-group edition is invalid.")
        release_id = _canonical_mbid(raw_id)
        if release_id not in release_ids:
            release_ids.append(release_id)
    return tuple(release_ids)


def _parse_cached_release_group_ids(
    payload: Mapping[str, object], *, limit: int
) -> tuple[str, ...]:
    raw_ids = payload.get("release_group_ids")
    if not isinstance(raw_ids, list) or len(raw_ids) > limit:
        raise ProviderResponseError("Cached MusicBrainz artwork album matches are invalid.")
    release_group_ids: list[str] = []
    for raw_id in raw_ids:
        if not isinstance(raw_id, str):
            raise ProviderResponseError("Cached MusicBrainz artwork album match is invalid.")
        group_id = _canonical_uuid(raw_id, label="release-group ID")
        if group_id not in release_group_ids:
            release_group_ids.append(group_id)
    return tuple(release_group_ids)


def _parse_exact_release_group_search(
    payload: Mapping[str, object],
    *,
    artist: str,
    album: str,
    limit: int,
) -> tuple[str, ...]:
    raw_groups = payload.get("release-groups")
    if raw_groups is None:
        raw_groups = []
    if not isinstance(raw_groups, list) or len(raw_groups) > limit:
        raise ProviderResponseError("MusicBrainz artwork album search results are invalid.")
    artist_key = _catalog_text_key(artist)
    album_key = _catalog_text_key(album)
    matches: list[str] = []
    for raw_group in raw_groups:
        if not isinstance(raw_group, Mapping):
            raise ProviderResponseError("MusicBrainz artwork album search result is invalid.")
        raw_id = raw_group.get("id")
        if not isinstance(raw_id, str):
            raise ProviderResponseError("MusicBrainz artwork album match lacks an ID.")
        title = _required_bounded_text(
            raw_group.get("title"), label="release-group title", max_length=500
        )
        credited_artist = _artist_credit(raw_group.get("artist-credit"))
        secondary_types = {
            value.casefold() for value in _secondary_types(raw_group.get("secondary-types"))
        }
        if (
            _catalog_text_key(title) != album_key
            or _catalog_text_key(credited_artist) != artist_key
            or secondary_types.intersection({"compilation", "dj-mix", "mixtape/street", "remix"})
        ):
            continue
        group_id = _canonical_uuid(raw_id, label="release-group ID")
        if group_id not in matches:
            matches.append(group_id)
    return tuple(matches)


def _parse_original_album_release_group_search(
    payload: Mapping[str, object],
    *,
    artist: str,
    album: str,
    limit: int,
    retrieved_at: datetime,
    from_cache: bool,
) -> tuple[MusicBrainzReleaseGroupClassification, ...]:
    """Accept only exact, artist-owned primary albums without secondary-release types."""

    raw_groups = payload.get("release-groups")
    if raw_groups is None:
        raw_groups = []
    if not isinstance(raw_groups, list) or len(raw_groups) > limit:
        raise ProviderResponseError("MusicBrainz album classification results are invalid.")
    artist_key = _catalog_text_key(artist)
    album_key = _catalog_text_key(album)
    disfavored_types = {
        "compilation",
        "dj-mix",
        "interview",
        "live",
        "mixtape/street",
        "remix",
        "soundtrack",
    }
    matches: list[MusicBrainzReleaseGroupClassification] = []
    for raw_group in raw_groups:
        if not isinstance(raw_group, Mapping):
            raise ProviderResponseError("MusicBrainz album classification result is invalid.")
        raw_id = raw_group.get("id")
        if not isinstance(raw_id, str):
            raise ProviderResponseError("MusicBrainz album classification lacks an ID.")
        title = _required_bounded_text(
            raw_group.get("title"), label="release-group title", max_length=500
        )
        credited_artist = _artist_credit(raw_group.get("artist-credit"))
        primary_type = _bounded_optional_text(
            raw_group.get("primary-type"), label="release-group primary type", max_length=64
        )
        secondary_types = {
            value.casefold() for value in _secondary_types(raw_group.get("secondary-types"))
        }
        first_release_date = _optional_release_date(
            raw_group.get("first-release-date"), label="release-group first release date"
        )
        if (
            _catalog_text_key(title) != album_key
            or _catalog_text_key(credited_artist) != artist_key
            or primary_type is None
            or primary_type.casefold() != "album"
            or secondary_types.intersection(disfavored_types)
        ):
            continue
        group_id = _canonical_uuid(raw_id, label="release-group ID")
        if all(item.release_group_id != group_id for item in matches):
            matches.append(
                MusicBrainzReleaseGroupClassification(
                    release_group_id=group_id,
                    title=title,
                    artist_credit=credited_artist,
                    first_release_date=first_release_date,
                    primary_type=primary_type,
                    secondary_types=tuple(sorted(secondary_types)),
                    retrieved_at=_as_utc(retrieved_at),
                    from_cache=from_cache,
                )
            )
    return tuple(matches)


def _parse_cached_original_album_release_groups(
    payload: Mapping[str, object],
    *,
    retrieved_at: datetime,
    limit: int,
) -> tuple[MusicBrainzReleaseGroupClassification, ...]:
    raw_groups = payload.get("release_groups")
    if not isinstance(raw_groups, list) or len(raw_groups) > limit:
        raise ProviderResponseError("Cached MusicBrainz album classifications are invalid.")
    groups: list[MusicBrainzReleaseGroupClassification] = []
    for raw_group in raw_groups:
        if not isinstance(raw_group, Mapping):
            raise ProviderResponseError("Cached MusicBrainz album classification is invalid.")
        raw_release_group_id = raw_group.get("release_group_id")
        if not isinstance(raw_release_group_id, str):
            raise ProviderResponseError("Cached MusicBrainz release-group ID is invalid.")
        secondary_types = _secondary_types(raw_group.get("secondary_types"))
        primary_type = _required_bounded_text(
            raw_group.get("primary_type"), label="cached release-group primary type", max_length=64
        )
        if primary_type.casefold() != "album" or {
            item.casefold() for item in secondary_types
        }.intersection(
            {"compilation", "dj-mix", "interview", "live", "mixtape/street", "remix", "soundtrack"}
        ):
            raise ProviderResponseError("Cached MusicBrainz album classification is unsafe.")
        groups.append(
            MusicBrainzReleaseGroupClassification(
                release_group_id=_canonical_uuid(raw_release_group_id, label="release-group ID"),
                title=_required_bounded_text(
                    raw_group.get("title"), label="cached release-group title", max_length=500
                ),
                artist_credit=_required_bounded_text(
                    raw_group.get("artist_credit"),
                    label="cached release-group artist",
                    max_length=500,
                ),
                first_release_date=_optional_release_date(
                    raw_group.get("first_release_date"),
                    label="cached release-group first release date",
                ),
                primary_type=primary_type,
                secondary_types=secondary_types,
                retrieved_at=_as_utc(retrieved_at),
                from_cache=True,
            )
        )
    return tuple(groups)


def _parse_song_release_group_search(
    payload: Mapping[str, object],
    *,
    artist: str,
    title: str,
    limit: int,
    any_side: bool = False,
) -> tuple[str, ...]:
    raw_groups = payload.get("release-groups")
    if raw_groups is None:
        raw_groups = []
    if not isinstance(raw_groups, list) or len(raw_groups) > limit:
        raise ProviderResponseError("MusicBrainz song release results are invalid.")
    artist_key = _catalog_text_key(artist)
    title_key = _catalog_text_key(title)
    matches: list[tuple[str, str]] = []
    for raw_group in raw_groups:
        if not isinstance(raw_group, Mapping):
            raise ProviderResponseError("MusicBrainz song release result is invalid.")
        raw_id = raw_group.get("id")
        if not isinstance(raw_id, str):
            raise ProviderResponseError("MusicBrainz song release match lacks an ID.")
        group_title = _required_bounded_text(
            raw_group.get("title"), label="release-group title", max_length=500
        )
        group_key = _catalog_text_key(group_title)
        credited_artist = _artist_credit(raw_group.get("artist-credit"))
        primary_type = _bounded_optional_text(
            raw_group.get("primary-type"), label="release-group primary type", max_length=64
        )
        secondary_types = {
            value.casefold() for value in _secondary_types(raw_group.get("secondary-types"))
        }
        first_release_date = _optional_release_date(
            raw_group.get("first-release-date"), label="release-group first release date"
        )
        credit_key = _catalog_text_key(credited_artist)
        if any_side:
            # Keys have no spaces ("thefouracesfeatalalberts"): the credit may add a featured
            # name after the artist, introduced by a connector.
            artist_matches = credit_key == artist_key or (
                credit_key.startswith(artist_key)
                and credit_key[len(artist_key) :].startswith(_FEATURED_CREDIT_CONNECTORS)
            )
            sides = [group_key, *(_catalog_text_key(side) for side in group_title.split("/"))]
            title_matches = any(side.startswith(title_key) for side in sides if side)
        else:
            artist_matches = credit_key == artist_key
            title_matches = group_key.startswith(title_key)
        if (
            not artist_matches
            or primary_type is None
            or primary_type.casefold() not in {"single", "ep"}
            or not title_matches
            or secondary_types.intersection({"compilation", "dj-mix", "mixtape/street", "remix"})
        ):
            continue
        group_id = _canonical_uuid(raw_id, label="release-group ID")
        if all(existing_id != group_id for _date, existing_id in matches):
            matches.append((first_release_date or "9999", group_id))
    return tuple(group_id for _date, group_id in sorted(matches))


def _parse_search_hits(
    payload: Mapping[str, object],
    retrieved_at: datetime,
    *,
    limit: int,
    from_cache: bool,
) -> tuple[MusicBrainzSearchHit, ...]:
    raw_recordings = payload.get("recordings")
    if raw_recordings is None:
        raw_recordings = []
    if not isinstance(raw_recordings, list):
        raise ProviderResponseError("MusicBrainz recording search results are invalid.")
    if len(raw_recordings) > limit:
        raise ProviderResponseError("MusicBrainz recording search exceeded its result limit.")
    hits: list[MusicBrainzSearchHit] = []
    for raw in raw_recordings:
        if not isinstance(raw, Mapping):
            raise ProviderResponseError("MusicBrainz recording search result is invalid.")
        recording_id = raw.get("id")
        if not isinstance(recording_id, str):
            raise ProviderResponseError("MusicBrainz search result lacks a recording ID.")
        raw_score = raw.get("score", 0)
        try:
            score_percent = float(raw_score)
        except (TypeError, ValueError) as error:
            raise ProviderResponseError("MusicBrainz search score is invalid.") from error
        if not 0 <= score_percent <= 100:
            raise ProviderResponseError("MusicBrainz search score is invalid.")
        raw_length = raw.get("length")
        if raw_length is None:
            duration_ms = None
        elif isinstance(raw_length, bool) or not isinstance(raw_length, int) or raw_length < 0:
            raise ProviderResponseError("MusicBrainz search duration is invalid.")
        else:
            duration_ms = raw_length
        artist_credit, raw_identities = _artist_credit_details(raw.get("artist-credit"))
        cached_identities = _parse_cached_artist_identities(raw.get("artist-identities"))
        original_album_hint = _search_original_album_hint(raw)
        soundtrack_debut = _search_soundtrack_debut(raw)
        hits.append(
            MusicBrainzSearchHit(
                recording_id=_canonical_mbid(recording_id),
                title=_required_bounded_text(
                    raw.get("title"), label="search result title", max_length=500
                ),
                artist_credit=artist_credit,
                duration_ms=duration_ms,
                score=score_percent / 100,
                retrieved_at=_as_utc(retrieved_at),
                from_cache=from_cache,
                artist_identities=cached_identities or raw_identities,
                original_album_hint=original_album_hint,
                soundtrack_debut=soundtrack_debut,
            )
        )
    return tuple(hits)


_SEARCH_RELEASE_DATE = re.compile(r"\d{4}(?:-\d{2}(?:-\d{2})?)?")


def _search_soundtrack_debut(recording: Mapping[str, object]) -> tuple[str, str] | None:
    """The earliest official soundtrack album among an indexed search result's releases (0.7.19).

    Returns ``(date, title)``. A year-only date sorts after the dated releases of its year, like
    the VA-original order, so the result never claims more precision than MusicBrainz gives.
    """

    if "soundtrack-debut" in recording:
        cached = recording.get("soundtrack-debut")
        if cached is None:
            return None
        if (
            not isinstance(cached, Mapping)
            or not isinstance(cached.get("date"), str)
            or not isinstance(cached.get("title"), str)
            or not _SEARCH_RELEASE_DATE.fullmatch(str(cached.get("date")))
        ):
            raise ProviderResponseError("Cached MusicBrainz soundtrack debut is invalid.")
        return str(cached["date"]), str(cached["title"])
    raw_releases = recording.get("releases")
    if not isinstance(raw_releases, list):
        return None
    earliest: tuple[tuple[int, int, int], str, str] | None = None
    for raw_release in raw_releases[:100]:
        if not isinstance(raw_release, Mapping):
            continue
        raw_group = raw_release.get("release-group")
        if not isinstance(raw_group, Mapping):
            continue
        primary_type = raw_group.get("primary-type")
        secondary_types = raw_group.get("secondary-types", [])
        if (
            not isinstance(primary_type, str)
            or primary_type.casefold() != "album"
            or not isinstance(secondary_types, list)
            or "soundtrack"
            not in {value.strip().casefold() for value in secondary_types if isinstance(value, str)}
        ):
            continue
        status = raw_release.get("status")
        if status is not None and (not isinstance(status, str) or status.casefold() != "official"):
            continue
        release_date = raw_release.get("date")
        title = raw_release.get("title") or raw_group.get("title")
        if (
            not isinstance(release_date, str)
            or not _SEARCH_RELEASE_DATE.fullmatch(release_date)
            or not isinstance(title, str)
            or not title.strip()
        ):
            continue
        parts = [int(part) for part in release_date.split("-")]
        order = (parts[0], parts[1] if len(parts) > 1 else 13, parts[2] if len(parts) > 2 else 32)
        if earliest is None or order < earliest[0]:
            earliest = (order, release_date, title.strip()[:500])
    return None if earliest is None else (earliest[1], earliest[2])


def _search_original_album_hint(recording: Mapping[str, object]) -> bool:
    """Use the indexed search response to prioritize likely original-album dossiers.

    The hint only changes request order. Final selection still requires the complete recording and
    release-group dossier, so incomplete search results cannot weaken release safety.
    """

    cached_hint = recording.get("original-album-hint")
    if cached_hint is not None:
        if not isinstance(cached_hint, bool):
            raise ProviderResponseError("Cached MusicBrainz original-album hint is invalid.")
        return cached_hint
    raw_releases = recording.get("releases")
    if not isinstance(raw_releases, list):
        return False
    disfavored = {
        "compilation",
        "dj-mix",
        "interview",
        "live",
        "mixtape/street",
        "remix",
        "soundtrack",
    }
    for raw_release in raw_releases[:100]:
        if not isinstance(raw_release, Mapping):
            continue
        raw_group = raw_release.get("release-group")
        if not isinstance(raw_group, Mapping):
            continue
        primary_type = raw_group.get("primary-type")
        secondary_types = raw_group.get("secondary-types", [])
        if not isinstance(primary_type, str) or not isinstance(secondary_types, list):
            continue
        folded_secondary = {
            value.strip().casefold()
            for value in secondary_types
            if isinstance(value, str) and value.strip()
        }
        if primary_type.casefold() == "album" and not folded_secondary.intersection(disfavored):
            return True
    return False


def _lucene_phrase(value: str) -> str:
    """Escape user-controlled text inside one quoted MusicBrainz Lucene phrase.

    Compatibility-fold first: library tags often carry look-alike punctuation (U+2024 ONE DOT
    LEADER, as in "S<U+2024>O<U+2024>S", U+2236 RATIO for ":") that MusicBrainz indexes as ASCII.
    """

    value = unicodedata.normalize("NFKC", value)
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _catalog_text_key(value: str) -> str:
    """Return a punctuation-insensitive key for independently verified catalog cues."""

    normalized = (
        unicodedata.normalize("NFKC", value).casefold().replace("&", " and ").replace("+", " and ")
    )
    return "".join(character for character in normalized if character.isalnum())


def _catalog_artist_query(value: str) -> str:
    """Use the catalog's conventional spelling for symbolic artist-credit joiners."""

    return " ".join(value.replace("&", " and ").replace("+", " and ").split())


def _parse_dated_releases(payload: Mapping[str, object]) -> tuple[MusicBrainzDatedRelease, ...]:
    """Parse a trimmed release browse; an edition with an unusable field is skipped (0.7.30)."""

    raw_releases = payload.get("releases")
    if not isinstance(raw_releases, list) or len(raw_releases) > 100:
        raise ProviderResponseError("MusicBrainz dated releases are invalid.")
    releases: list[MusicBrainzDatedRelease] = []
    for raw_release in raw_releases:
        if not isinstance(raw_release, Mapping):
            continue
        raw_id, title = raw_release.get("id"), raw_release.get("title")
        if not isinstance(raw_id, str) or not isinstance(title, str) or not title.strip():
            continue
        try:
            release_id = _canonical_uuid(raw_id, label="release ID")
            release_date = _optional_release_date(raw_release.get("date"), label="release date")
        except ProviderResponseError:
            continue
        country = raw_release.get("country")
        front = raw_release.get("front")
        if any(release.release_id == release_id for release in releases):
            continue
        releases.append(
            MusicBrainzDatedRelease(
                release_id=release_id,
                title=title.strip()[:500],
                date=release_date,
                country=country if isinstance(country, str) and country else None,
                has_front=front if isinstance(front, bool) else None,
            )
        )
    return tuple(releases)


def _canonical_mbid(value: str) -> str:
    return _canonical_uuid(value, label="recording ID")


def _canonical_uuid(value: str, *, label: str) -> str:
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError) as error:
        raise ProviderResponseError(f"MusicBrainz {label} must be a UUID.") from error
    return str(parsed)


def _parse_recording(
    payload: Mapping[str, object],
    retrieved_at: datetime,
    *,
    expected_recording_id: str,
    from_cache: bool,
) -> MusicBrainzRecording:
    recording_id = payload.get("id")
    title = payload.get("title")
    if not isinstance(recording_id, str):
        raise ProviderResponseError(
            "MusicBrainz recording response lacks required identity fields."
        )
    canonical_id = _canonical_mbid(recording_id)
    if canonical_id != expected_recording_id:
        raise RecordingIdentityChangedError(
            "MusicBrainz response did not match the requested recording."
        )
    clean_title = _required_bounded_text(title, label="recording title", max_length=500)
    artist_credit, raw_identities = _artist_credit_details(payload.get("artist-credit"))
    cached_identities = _parse_cached_artist_identities(payload.get("artist-identities"))
    if not artist_credit:
        raise ProviderResponseError("MusicBrainz recording title and artist must not be blank.")
    raw_length = payload.get("length")
    if raw_length is None:
        duration_ms = None
    elif isinstance(raw_length, bool) or not isinstance(raw_length, int) or raw_length < 0:
        raise ProviderResponseError("MusicBrainz recording duration is invalid.")
    else:
        duration_ms = raw_length
    releases: list[MusicBrainzRelease] = []
    raw_releases = payload.get("releases")
    if raw_releases is not None:
        if not isinstance(raw_releases, list):
            raise ProviderResponseError("MusicBrainz releases must be a list.")
        if len(raw_releases) > _MAX_RELEASES_PER_RECORDING:
            raise ProviderResponseError("MusicBrainz response contains too many releases.")
        for raw_release in raw_releases:
            parsed_release = _parse_release(raw_release, from_cache=from_cache)
            releases.append(parsed_release)
    genres = _parse_genres(payload.get("genres"))
    return MusicBrainzRecording(
        recording_id=canonical_id,
        title=clean_title,
        artist_credit=artist_credit,
        duration_ms=duration_ms,
        releases=_release_chronology(releases),
        retrieved_at=_as_utc(retrieved_at),
        from_cache=from_cache,
        genres=genres,
        artist_identities=cached_identities or raw_identities,
        disambiguation=_lenient_disambiguation(payload.get("disambiguation")),
    )


def _parse_genres(raw_genres: object) -> tuple[str, ...]:
    if raw_genres is None:
        return ()
    if not isinstance(raw_genres, list) or len(raw_genres) > 100:
        raise ProviderResponseError("MusicBrainz recording genres are invalid.")
    ranked: list[tuple[int, str]] = []
    seen: set[str] = set()
    for raw in raw_genres:
        if not isinstance(raw, Mapping):
            raise ProviderResponseError("MusicBrainz recording genre is invalid.")
        name = _required_bounded_text(raw.get("name"), label="recording genre", max_length=100)
        count = raw.get("count", 0)
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ProviderResponseError("MusicBrainz recording genre count is invalid.")
        key = name.casefold()
        if key not in seen:
            seen.add(key)
            ranked.append((count, name.title()))
    ranked.sort(key=lambda item: (-item[0], item[1].casefold()))
    return tuple(name for _count, name in ranked[:5])


def _parse_release(raw_release: object, *, from_cache: bool = False) -> MusicBrainzRelease:
    if not isinstance(raw_release, Mapping):
        raise ProviderResponseError("MusicBrainz release must be an object.")
    release_id = raw_release.get("id")
    title = raw_release.get("title")
    if not isinstance(release_id, str):
        raise ProviderResponseError("MusicBrainz release lacks required identity fields.")
    clean_release_id = release_id.strip()
    clean_title = _required_bounded_text(title, label="release title", max_length=500)
    if not clean_release_id:
        raise ProviderResponseError("MusicBrainz release identity fields must not be blank.")
    raw_group = raw_release.get("release-group")
    if raw_group is not None and not isinstance(raw_group, Mapping):
        raise ProviderResponseError("MusicBrainz release group must be an object.")
    group = raw_group if isinstance(raw_group, Mapping) else {}
    release_group_id = _bounded_optional_text(
        group.get("id"), label="release-group ID", max_length=100
    )
    raw_secondary_types = group.get("secondary-types")
    secondary_types = _secondary_types(raw_secondary_types)
    parsed_artist_credit, identities = _artist_credit_details(raw_release.get("artist-credit"))
    if from_cache and not identities:
        identities = _parse_cached_artist_identities(raw_release.get("artist-identities"))
    return MusicBrainzRelease(
        release_id=_canonical_uuid(clean_release_id, label="release ID"),
        title=clean_title,
        date=_optional_release_date(raw_release.get("date"), label="release date"),
        country=_bounded_optional_text(
            raw_release.get("country"), label="release country", max_length=32
        ),
        status=_bounded_optional_text(
            raw_release.get("status"), label="release status", max_length=64
        ),
        release_group_id=(
            _canonical_uuid(release_group_id, label="release-group ID")
            if release_group_id is not None
            else None
        ),
        release_group_title=_bounded_optional_text(
            group.get("title"), label="release-group title", max_length=500
        ),
        release_group_first_release_date=_optional_release_date(
            group.get("first-release-date"), label="release-group first-release date"
        ),
        secondary_types=secondary_types,
        primary_type=_bounded_optional_text(
            group.get("primary-type"), label="release-group primary type", max_length=100
        ),
        artist_credit=parsed_artist_credit or None,
        artist_identities=identities,
        disambiguation=_lenient_disambiguation(raw_release.get("disambiguation")),
        artist_credit_names=_lenient_artist_credit_names(
            raw_release.get("artist-credit-names"), raw_release.get("artist-credit")
        ),
    )


def _lenient_artist_credit_names(saved: object, raw_credit: object) -> tuple[str, ...] | None:
    """The names a release's artist credit lists, one per artist, or None when unknown (0.7.73).

    ``saved`` is the list a 0.7.73 cache entry keeps; otherwise MusicBrainz's own credit, whose
    every entry carries a join phrase, is read. A cache entry written before 0.7.73 kept the joined
    credit as one name without a join phrase, which says nothing about how many artists it names.
    Never a reason to refuse the recording.
    """

    if isinstance(saved, list):
        names = [" ".join(item.split())[:500] for item in saved if isinstance(item, str)]
        return tuple(name for name in names if name) or None
    if not isinstance(raw_credit, list) or not raw_credit or len(raw_credit) > 32:
        return None
    found: list[str] = []
    for item in raw_credit:
        if not isinstance(item, Mapping) or "joinphrase" not in item:
            return None
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            artist = item.get("artist")
            name = artist.get("name") if isinstance(artist, Mapping) else None
        if not isinstance(name, str) or not name.strip():
            return None
        found.append(" ".join(name.split())[:500])
    return tuple(found)


def _lenient_disambiguation(value: object) -> str | None:
    """A release disambiguation (0.7.69), bounded; never a reason to refuse the recording."""

    if not isinstance(value, str):
        return None
    clean = " ".join(value.split())
    return clean[:200] or None


_MAXIMUM_EDITION_MEDIA = 12
_MAXIMUM_EDITION_TRACKS = 60


def _parse_edition(raw_release: object) -> MusicBrainzEdition | None:
    if not isinstance(raw_release, Mapping):
        return None
    release_id = raw_release.get("id")
    if not isinstance(release_id, str):
        return None
    date = raw_release.get("date")
    country = raw_release.get("country")
    tracks: list[MusicBrainzEditionTrack] = []
    media = [medium for medium in raw_release.get("media") or () if isinstance(medium, Mapping)]
    for index, medium in enumerate(media[:_MAXIMUM_EDITION_MEDIA], start=1):
        disc = medium.get("position")
        disc = disc if isinstance(disc, int) and disc > 0 else index
        raw_tracks = [track for track in medium.get("tracks") or () if isinstance(track, Mapping)]
        count = medium.get("track-count")
        count = count if isinstance(count, int) and count > 0 else len(raw_tracks)
        for number, track in enumerate(raw_tracks[:_MAXIMUM_EDITION_TRACKS], start=1):
            recording = track.get("recording")
            recording_id = recording.get("id") if isinstance(recording, Mapping) else None
            first_release = (
                recording.get("first-release-date") if isinstance(recording, Mapping) else None
            )
            title = track.get("title")
            position = track.get("position")
            if not (isinstance(title, str) and title.strip() and isinstance(recording_id, str)):
                continue
            tracks.append(
                MusicBrainzEditionTrack(
                    disc=disc,
                    disc_track_count=count,
                    position=position if isinstance(position, int) and position > 0 else number,
                    title=title,
                    recording_id=_canonical_uuid(recording_id, label="recording ID"),
                    first_release_date=(
                        first_release
                        if isinstance(first_release, str) and first_release[:4].isdigit()
                        else None
                    ),
                )
            )
    if not tracks:
        return None
    return MusicBrainzEdition(
        release_id=_canonical_uuid(release_id, label="release ID"),
        date=date if isinstance(date, str) and date else None,
        country=country if isinstance(country, str) and country else None,
        disc_count=max(1, min(len(media), _MAXIMUM_EDITION_MEDIA)),
        tracks=tuple(tracks),
    )


def _edition_to_cache(edition: MusicBrainzEdition) -> dict[str, object]:
    return {
        "release_id": edition.release_id,
        "date": edition.date,
        "country": edition.country,
        "disc_count": edition.disc_count,
        "tracks": [
            [
                track.disc,
                track.disc_track_count,
                track.position,
                track.title,
                track.recording_id,
                track.first_release_date,
            ]
            for track in edition.tracks
        ],
    }


def _edition_from_cache(item: Mapping[str, object]) -> MusicBrainzEdition:
    raw_tracks = item.get("tracks")
    release_id = item.get("release_id")
    disc_count = item.get("disc_count")
    if not isinstance(raw_tracks, list) or not isinstance(release_id, str):
        raise ProviderResponseError("Cached MusicBrainz edition is invalid.")
    date = item.get("date")
    country = item.get("country")
    return MusicBrainzEdition(
        release_id=release_id,
        date=date if isinstance(date, str) else None,
        country=country if isinstance(country, str) else None,
        disc_count=disc_count if isinstance(disc_count, int) else 1,
        tracks=tuple(
            MusicBrainzEditionTrack(
                int(raw[0]),
                int(raw[1]),
                int(raw[2]),
                str(raw[3]),
                str(raw[4]),
                raw[5] if len(raw) == 6 and isinstance(raw[5], str) else None,
            )
            for raw in raw_tracks
            if isinstance(raw, list) and len(raw) in {5, 6}
        ),
    )


def _artist_credit(raw_credit: object) -> str:
    return _artist_credit_details(raw_credit)[0]


def _artist_credit_details(
    raw_credit: object,
) -> tuple[str, tuple[MusicBrainzArtistIdentity, ...]]:
    """Parse one display credit while retaining stable artist IDs and provider names."""

    if not isinstance(raw_credit, list):
        return "", ()
    if len(raw_credit) > 32:
        raise ProviderResponseError("MusicBrainz artist credit is too long.")
    parts: list[str] = []
    identities: list[MusicBrainzArtistIdentity] = []
    for item in raw_credit:
        if not isinstance(item, Mapping):
            raise ProviderResponseError("MusicBrainz artist credit is invalid.")
        artist = item.get("artist")
        if artist is not None and not isinstance(artist, Mapping):
            raise ProviderResponseError("MusicBrainz artist credit is invalid.")
        raw_name = item.get("name")
        if raw_name is None:
            raw_name = artist.get("name") if isinstance(artist, Mapping) else None
        name = _required_bounded_text(raw_name, label="artist name", max_length=500)
        parts.append(name)
        join_phrase = item.get("joinphrase")
        if join_phrase is not None and (not isinstance(join_phrase, str) or len(join_phrase) > 100):
            raise ProviderResponseError("MusicBrainz artist-credit join phrase is invalid.")
        if isinstance(artist, Mapping):
            raw_artist_id = artist.get("id")
            artist_id = (
                None
                if raw_artist_id is None
                else _canonical_uuid(
                    _required_bounded_text(
                        raw_artist_id,
                        label="artist ID",
                        max_length=100,
                    ),
                    label="artist ID",
                )
            )
            canonical_name = _bounded_optional_text(
                artist.get("name"), label="canonical artist name", max_length=500
            )
            sort_name = _bounded_optional_text(
                artist.get("sort-name"), label="artist sort name", max_length=500
            )
            aliases = _parse_artist_alias_names(artist.get("aliases"))
            identities.append(
                MusicBrainzArtistIdentity(
                    artist_id=artist_id,
                    credited_name=name,
                    canonical_name=canonical_name,
                    sort_name=sort_name,
                    aliases=aliases,
                    join_phrase=(join_phrase or "") if len(raw_credit) > 1 else None,
                )
            )
        if join_phrase is not None:
            parts.append(join_phrase)
    combined = "".join(parts).strip()
    if len(combined) > 500:
        raise ProviderResponseError("MusicBrainz artist credit is too long.")
    return combined, tuple(identities)


def _parse_artist_alias_names(raw_aliases: object) -> tuple[str, ...]:
    if raw_aliases is None:
        return ()
    if not isinstance(raw_aliases, list) or len(raw_aliases) > 256:
        raise ProviderResponseError("MusicBrainz artist aliases are invalid.")
    values: list[str] = []
    for raw in raw_aliases:
        if not isinstance(raw, Mapping):
            raise ProviderResponseError("MusicBrainz artist alias is invalid.")
        value = _bounded_optional_text(raw.get("name"), label="artist alias", max_length=500)
        if value is not None and value.casefold() not in {item.casefold() for item in values}:
            values.append(value)
    return tuple(values)


def _artist_identities_payload(
    identities: tuple[MusicBrainzArtistIdentity, ...],
) -> list[dict[str, object]]:
    return [
        {
            "artist_id": identity.artist_id,
            "credited_name": identity.credited_name,
            "canonical_name": identity.canonical_name,
            "sort_name": identity.sort_name,
            "aliases": list(identity.aliases),
            **({"join_phrase": identity.join_phrase} if identity.join_phrase is not None else {}),
        }
        for identity in identities
    ]


def _parse_cached_artist_identities(
    raw_identities: object,
) -> tuple[MusicBrainzArtistIdentity, ...]:
    if raw_identities is None:
        return ()
    if not isinstance(raw_identities, list) or len(raw_identities) > 32:
        raise ProviderResponseError("Cached MusicBrainz artist identities are invalid.")
    identities: list[MusicBrainzArtistIdentity] = []
    for raw in raw_identities:
        if not isinstance(raw, Mapping):
            raise ProviderResponseError("Cached MusicBrainz artist identity is invalid.")
        raw_id = raw.get("artist_id")
        artist_id = (
            None
            if raw_id is None
            else _canonical_uuid(
                _required_bounded_text(raw_id, label="artist ID", max_length=100),
                label="artist ID",
            )
        )
        raw_aliases = raw.get("aliases", [])
        join_phrase = raw.get("join_phrase")
        if join_phrase is not None and (not isinstance(join_phrase, str) or len(join_phrase) > 100):
            raise ProviderResponseError("Cached MusicBrainz artist join phrase is invalid.")
        if not isinstance(raw_aliases, list) or len(raw_aliases) > 256:
            raise ProviderResponseError("Cached MusicBrainz artist aliases are invalid.")
        aliases = tuple(
            _required_bounded_text(value, label="artist alias", max_length=500)
            for value in raw_aliases
        )
        identities.append(
            MusicBrainzArtistIdentity(
                artist_id=artist_id,
                credited_name=_required_bounded_text(
                    raw.get("credited_name"), label="credited artist name", max_length=500
                ),
                canonical_name=_bounded_optional_text(
                    raw.get("canonical_name"),
                    label="canonical artist name",
                    max_length=500,
                ),
                sort_name=_bounded_optional_text(
                    raw.get("sort_name"), label="artist sort name", max_length=500
                ),
                aliases=aliases,
                join_phrase=join_phrase,
            )
        )
    return tuple(identities)


def _normalized_query_identity(value: str) -> str:
    """Share exact provider search caches across harmless case/Unicode/space variants."""

    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _required_bounded_text(value: object, *, label: str, max_length: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProviderResponseError(f"MusicBrainz {label} must not be blank.")
    clean = value.strip()
    if len(clean) > max_length:
        raise ProviderResponseError(f"MusicBrainz {label} is too long.")
    return clean


def _bounded_optional_text(value: object, *, label: str, max_length: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ProviderResponseError(f"MusicBrainz {label} must be text.")
    clean = value.strip()
    if not clean:
        return None
    if len(clean) > max_length:
        raise ProviderResponseError(f"MusicBrainz {label} is too long.")
    return clean


def _secondary_types(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > 32:
        raise ProviderResponseError("MusicBrainz secondary types are invalid.")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip() or len(item) > 100:
            raise ProviderResponseError("MusicBrainz secondary types are invalid.")
        items.append(item.strip())
    return tuple(items)


def _optional_release_date(value: object, *, label: str) -> str | None:
    clean = _bounded_optional_text(value, label=label, max_length=10)
    if clean is None:
        return None
    parts = clean.split("-")
    expected_lengths = (4, 2, 2)[: len(parts)]
    if (
        len(clean) not in {4, 7, 10}
        or len(parts) not in {1, 2, 3}
        or any(
            len(part) != expected or not part.isascii() or not part.isdigit()
            for part, expected in zip(parts, expected_lengths, strict=True)
        )
    ):
        raise ProviderResponseError(f"MusicBrainz {label} is invalid.")
    year = int(parts[0])
    if year < 1 or (len(parts) >= 2 and not 1 <= int(parts[1]) <= 12):
        raise ProviderResponseError(f"MusicBrainz {label} is invalid.")
    if len(parts) == 3:
        try:
            date(year, int(parts[1]), int(parts[2]))
        except ValueError as error:
            raise ProviderResponseError(f"MusicBrainz {label} is invalid.") from error
    return clean


def _release_date_order(value: str) -> tuple[int, int, int]:
    """A valid MusicBrainz date's order, a missing month or day after the known ones (0.7.32).

    The order of ``release_policy.release_date_order``: "2006" comes after "2006-02-27".
    """

    parts = [int(part) for part in value.split("-")]
    return (parts[0], parts[1] if len(parts) > 1 else 13, parts[2] if len(parts) > 2 else 32)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
