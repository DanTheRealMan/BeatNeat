"""Bounded public iTunes album-catalog artwork discovery."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from beatneat import __version__
from beatneat.domain.album_title import album_titles_match, ascii_quotes
from beatneat.providers.artwork_policy import provider_artwork_url_permitted
from beatneat.providers.cache import ProviderCache
from beatneat.providers.coverartarchive import ArtworkExplicitness, CoverArtImage
from beatneat.providers.http import HttpRequest, JsonHttpClient, ProviderResponseError
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_SEARCH_URL = "https://itunes.apple.com/search"
_LOOKUP_URL = "https://itunes.apple.com/lookup"
_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_MAX_RESULTS = 24
_MAX_TEXT = 300
_FULL_ARTWORK_DIMENSION = 3_000
# 0.7.69: the rendition discovery previews. Apple's artworkUrl100 is a 100 px thumbnail of a
# master embedded at up to 3,000 px; a 100 px preview lost every size tie-break against 225-320
# px archive scans of the same design and could not be judged by eye (reviewers replaced 81 of 96
# Apple recommendations with the same design from another provider). Apple serves a rendition no
# larger than its master, so the decoded preview records the true size up to 600 px.
_PREVIEW_ARTWORK_DIMENSION = 600
# 0.7.69: Apple's collectionExplicitness, as the image's explicitness.
_COLLECTION_EXPLICITNESS = {
    "explicit": "explicit",
    "cleaned": "clean",
    "notexplicit": "not_explicit",
}
_EXPLICITNESS_TERMS = {"explicit": "explicit", "clean": "cleaned", "not_explicit": "notExplicit"}
_ARTWORK_REQUEST_TIMEOUT_SECONDS = 12
_NEGATIVE_CACHE_HOURS = 6
_EDITION_QUALIFIERS = (
    "remaster",
    "remastered",
    "deluxe",
    "expanded",
    "anniversary",
    "special edition",
    "collector edition",
    "legacy edition",
    "bonus track",
)
_COMPILATION_COLLECTION_MARKERS = (
    "greatest hits",
    "best of",
    "very best",
    "anthology",
    "collection",
    "songs of the ",
    "hits of the ",
    "various artists",
    "essential",
    "singles",
    "retrospective",
    "biggest hits",
    "classic masters",
    "20th century masters",
    "millennium collection",
    "golden era",
    "history of",
    "looking back",
    "original master tapes",
    "golden oldies",
    "portrait of a legend",
    "for collectors only",
    "a man and his music",
    "ultimate ",
    "music of my life",
    "hit recordings",
    "time machine",
    "bonus track",
    "bonus edition",
    "anniversary deluxe edition",
)
# A counted career span is a retrospective ("100 Years of Bill Haley"); a bare "Years of" is
# not ("Years of Tears", Bobby "Blue" Bland's 1993 studio album). Mirrors release_policy.
_COUNTED_YEARS_OF_COLLECTION = re.compile(
    r"\b(?:\d{1,3}|ten|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|"
    r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\s"
    r"(?:one|two|three|four|five|six|seven|eight|nine)|golden)\s+years\s+of\b"
)
_TRACK_VARIANT_QUALIFIERS = frozenset(
    {
        "single",
        "single version",
        "mono",
        "mono version",
        "stereo",
        "stereo version",
        "radio edit",
        "remaster",
        "remastered",
    }
)


class ItunesArtworkGateway:
    """Search Apple's public album catalog without credentials or page scraping."""

    provider_name = "Apple iTunes"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int | None = 14,
        storefront_country: str = "",
    ) -> None:
        if cache_days is not None and cache_days < 1:
            raise ValueError("iTunes artwork cache duration must be at least one day.")
        if http_client.requests_per_second > 2.0:
            raise ValueError("iTunes artwork searches allow at most two requests per second.")
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._cache_days = cache_days
        self._storefront = storefront_country.strip().upper()
        if self._storefront and re.fullmatch(r"[A-Z]{2}", self._storefront) is None:
            raise ValueError("The Apple cover storefront needs a two-letter country code.")
        self._country = self._storefront or "US"

    def _storefront_key(self, key: str) -> str:
        return f"{key}:country:{self._storefront}" if self._storefront else key

    def lookup_collection(
        self,
        collection_id: int,
        *,
        artist: str,
        album: str,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]:
        """Bind cover bytes to one verified collection; never widen into a search."""

        if (
            isinstance(collection_id, bool)
            or not isinstance(collection_id, int)
            or not 0 < collection_id < 2**63
        ):
            raise ValueError("Exact iTunes artwork requires a positive collection ID.")
        safe_artist = _bounded_text(artist, "iTunes artist")
        safe_album = _bounded_text(album, "iTunes album")
        timestamp = _as_utc(self._now())
        cues = hashlib.sha256(f"{safe_artist}\0{safe_album}".encode()).hexdigest()
        cache_key = self._storefront_key(f"exact-collection-artwork:v1:{collection_id}:{cues}")
        cached = self._cache.get(provider="itunes", key=cache_key, now=timestamp)
        if cached is not None:
            images = _parse_exact_collection_artwork(
                cached.payload, collection_id, safe_artist, safe_album
            )
            if images or timestamp - _as_utc(cached.retrieved_at) < timedelta(
                hours=_NEGATIVE_CACHE_HOURS
            ):
                return images
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=_LOOKUP_URL + "?" + urlencode({"id": collection_id, "country": self._country}),
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                is_cancelled=is_cancelled,
            )
        )
        images = _parse_exact_collection_artwork(payload, collection_id, safe_artist, safe_album)
        self._cache.upsert(
            provider="itunes",
            key=cache_key,
            payload=dict(payload),
            retrieved_at=timestamp,
            expires_at=(
                timestamp + timedelta(hours=_NEGATIVE_CACHE_HOURS)
                if not images
                else None
                if self._cache_days is None
                else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return images

    def search(
        self,
        *,
        artist: str,
        album: str | None,
        title: str | None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]:
        """Return normalized front artwork for one bounded artist/album query."""

        safe_artist, subject = _search_terms(artist=artist, album=album, title=title)
        timestamp = _as_utc(self._now())
        safe_title = _bounded_text(title, "iTunes title") if title and title.strip() else ""
        cache_material = f"{safe_artist}\0{subject}\0{safe_title}".casefold().encode()
        # v10 invalidates results created before collaborative artist credits, generic-title
        # fallbacks, and optional-leading-article album matching were validated safely. The
        # precise track cue is both faster and safer for
        # recovering original-album artwork from a stale or compilation album value.
        cache_key = self._storefront_key(
            "album-search:v10:" + hashlib.sha256(cache_material).hexdigest()
        )
        cached = self._cache.get(provider="itunes", key=cache_key, now=timestamp)
        if cached is not None:
            cached_images = _parse_results(
                cached.payload, expected_artist=safe_artist, expected_subject=subject
            )
            # Catalog availability changes independently of local files. Retain successful
            # artwork for the configured cache lifetime, but do not let an old empty response
            # suppress later provider additions for days (a common independent-release case).
            if cached_images or timestamp - _as_utc(cached.retrieved_at) < timedelta(
                hours=_NEGATIVE_CACHE_HOURS
            ):
                return cached_images
        url = (
            _SEARCH_URL
            + "?"
            + urlencode(
                {
                    "term": f"{safe_artist} {subject}",
                    "media": "music",
                    "entity": "album",
                    "limit": str(_MAX_RESULTS),
                    "country": self._country,
                }
            )
        )
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=url,
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                is_cancelled=is_cancelled,
            )
        )
        images = _parse_results(payload, expected_artist=safe_artist, expected_subject=subject)
        if not images and safe_title:
            # Prefer one exact-song lookup before broad album searches. Besides avoiding
            # compilation artwork, this keeps a stale album value from consuming two more
            # 20-second requests before the track title can recover the original album cover.
            fallback_url = (
                _SEARCH_URL
                + "?"
                + urlencode(
                    {
                        "term": safe_title,
                        "media": "music",
                        "entity": "song",
                        "attribute": "songTerm",
                        "limit": str(_MAX_RESULTS),
                        "country": self._country,
                    }
                )
            )
            fallback_payload = self._http_client.request_json(
                HttpRequest(
                    method="GET",
                    url=fallback_url,
                    headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                    body=None,
                    timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                    is_cancelled=is_cancelled,
                )
            )
            images = _parse_track_artwork_results(
                fallback_payload,
                expected_artist=safe_artist,
                expected_title=safe_title,
            )
        if not images and album and album.strip():
            album_only_url = (
                _SEARCH_URL
                + "?"
                + urlencode(
                    {
                        "term": subject,
                        "media": "music",
                        "entity": "album",
                        "attribute": "albumTerm",
                        "limit": str(_MAX_RESULTS),
                        "country": self._country,
                    }
                )
            )
            album_only_payload = self._http_client.request_json(
                HttpRequest(
                    method="GET",
                    url=album_only_url,
                    headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                    body=None,
                    timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                    is_cancelled=is_cancelled,
                )
            )
            images = _parse_results(
                album_only_payload,
                expected_artist=safe_artist,
                expected_subject=subject,
                require_artist_match=False,
            )
        if not images and album and album.strip() and not self._storefront:
            # Some independent, tribute, and non-US editions are absent from the US storefront.
            # One additional storefront lookup stays bounded while allowing an exact album title
            # to recover canonical artwork even when the filename artist is a featured performer.
            international_url = (
                _SEARCH_URL
                + "?"
                + urlencode(
                    {
                        "term": subject,
                        "media": "music",
                        "entity": "album",
                        "attribute": "albumTerm",
                        "limit": str(_MAX_RESULTS),
                        "country": "GB",
                    }
                )
            )
            international_payload = self._http_client.request_json(
                HttpRequest(
                    method="GET",
                    url=international_url,
                    headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                    body=None,
                    timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                    is_cancelled=is_cancelled,
                )
            )
            images = _parse_results(
                international_payload,
                expected_artist=safe_artist,
                expected_subject=subject,
                require_artist_match=False,
            )
        normalized: dict[str, object] = {
            "resultCount": len(images),
            "results": [
                {
                    "wrapperType": "collection",
                    "collectionType": "Album",
                    "collectionId": image.image_id,
                    "artistName": _comment_part(image.comment, 0),
                    "collectionName": _comment_part(image.comment, 1),
                    "collectionViewUrl": image.provider_url,
                    # 0.7.69: the 100 px thumbnail (the preview is derived from it).
                    "artworkUrl100": dict(image.thumbnail_urls).get(
                        "100", image.preferred_thumbnail_url
                    ),
                    **_explicitness_payload(image),
                }
                for image in images
            ],
        }
        self._cache.upsert(
            provider="itunes",
            key=cache_key,
            payload=normalized,
            retrieved_at=timestamp,
            expires_at=(
                timestamp + timedelta(hours=_NEGATIVE_CACHE_HOURS)
                if not images
                else None
                if self._cache_days is None
                else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return images

    def search_album(
        self,
        *,
        artist: str,
        album: str,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]:
        """Covers of one reviewer-named album: the act's, else any act's of that title (0.7.30).

        A reviewer-supplied album (``review.approve_values``) is authoritative, so the song-title
        fallback of ``search`` never runs: for The Kings' "The Kings Are Here" (1980) it found
        the 2000 "The Kings Are Here and More" CD through the song. An album matches by
        ``album_titles_match``: exactly, without a trailing qualifier ("The Man With the Golden
        Gun (Original Motion Picture Soundtrack)") or by its main title before a subtitle. The
        artist-qualified search keeps the act's albums; when it has none, the album-title search
        (US, then GB) keeps every act's album of that title, the act's likeliest first, and the
        caller's another-act guard drops the others' albums.
        """

        safe_artist = _bounded_text(artist, "iTunes artist")
        safe_album = _bounded_text(album, "iTunes album")
        timestamp = _as_utc(self._now())
        material = f"{safe_artist}\0{safe_album}".casefold().encode()
        cache_key = self._storefront_key(
            "reviewer-album-search:v1:" + hashlib.sha256(material).hexdigest()
        )
        cached = self._cache.get(provider="itunes", key=cache_key, now=timestamp)
        if cached is not None:
            cached_images = _parse_results(
                cached.payload,
                expected_artist=safe_artist,
                expected_subject=safe_album,
                require_artist_match=False,
                reviewer_album=True,
            )
            if cached_images or timestamp - _as_utc(cached.retrieved_at) < timedelta(
                hours=_NEGATIVE_CACHE_HOURS
            ):
                return cached_images
        term_artist, term_album = ascii_quotes(safe_artist), ascii_quotes(safe_album)
        queries: tuple[tuple[dict[str, str], bool], ...] = (
            ({"term": f"{term_artist} {term_album}", "country": self._country}, True),
            ({"term": term_album, "attribute": "albumTerm", "country": self._country}, False),
        )
        if not self._storefront:
            queries += (({"term": term_album, "attribute": "albumTerm", "country": "GB"}, False),)
        images: tuple[CoverArtImage, ...] = ()
        for parameters, require_artist_match in queries:
            payload = self._http_client.request_json(
                HttpRequest(
                    method="GET",
                    url=_SEARCH_URL
                    + "?"
                    + urlencode(
                        {
                            **parameters,
                            "media": "music",
                            "entity": "album",
                            "limit": str(_MAX_RESULTS),
                        }
                    ),
                    headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                    body=None,
                    timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                    is_cancelled=is_cancelled,
                )
            )
            images = _parse_results(
                payload,
                expected_artist=safe_artist,
                expected_subject=safe_album,
                require_artist_match=require_artist_match,
                reviewer_album=True,
            )
            if images:
                break
        normalized: dict[str, object] = {
            "resultCount": len(images),
            "results": [
                {
                    "wrapperType": "collection",
                    "collectionType": "Album",
                    "collectionId": image.image_id,
                    "artistName": _comment_part(image.comment, 0),
                    "collectionName": _comment_part(image.comment, 1),
                    "collectionViewUrl": image.provider_url,
                    # 0.7.69: the 100 px thumbnail (the preview is derived from it).
                    "artworkUrl100": dict(image.thumbnail_urls).get(
                        "100", image.preferred_thumbnail_url
                    ),
                    **_explicitness_payload(image),
                }
                for image in images
            ],
        }
        self._cache.upsert(
            provider="itunes",
            key=cache_key,
            payload=normalized,
            retrieved_at=timestamp,
            expires_at=(
                timestamp + timedelta(hours=_NEGATIVE_CACHE_HOURS)
                if not images
                else None
                if self._cache_days is None
                else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return images


def itunes_collection_number(release_id: str | None) -> int | None:
    """Parse only a canonical, bounded Apple collection namespace, never an MBID."""

    if not release_id or re.fullmatch(r"itunes-collection-[1-9][0-9]{0,18}", release_id) is None:
        return None
    number = int(release_id.removeprefix("itunes-collection-"))
    return number if number < 2**63 else None


def _parse_exact_collection_artwork(
    payload: Mapping[str, object], collection_id: int, artist: str, album: str
) -> tuple[CoverArtImage, ...]:
    count, rows = payload.get("resultCount"), payload.get("results")
    if (
        isinstance(count, bool)
        or not isinstance(count, int)
        or count not in (0, 1)
        or not isinstance(rows, list)
        or len(rows) != count
    ):
        raise ProviderResponseError("Exact iTunes artwork collection response is not singular.")
    if not rows:
        return ()
    row = rows[0]
    if not isinstance(row, Mapping):
        raise ProviderResponseError("Exact iTunes artwork collection is invalid.")
    if row.get("wrapperType") != "collection" or row.get("collectionType") != "Album":
        return ()
    if isinstance(row.get("collectionId"), bool) or row.get("collectionId") != collection_id:
        raise ProviderResponseError("Exact iTunes artwork collection ID differs from its request.")
    actual_artist = _bounded_text(row.get("artistName"), "iTunes artist")
    actual_album = _bounded_text(row.get("collectionName"), "iTunes album")
    if _catalog_key(actual_artist) != _catalog_key(artist) or _catalog_key(
        actual_album
    ) != _catalog_key(album):
        return ()
    return _parse_results(payload, expected_artist=artist, expected_subject=album)


class ItunesOriginalAlbumGateway:
    """Find artist-album context in Apple's public track catalog."""

    provider_name = "Apple Music catalog"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int | None = 14,
    ) -> None:
        if cache_days is not None and cache_days < 1:
            raise ValueError("Apple catalog cache duration must be at least one day.")
        if http_client.requests_per_second > 2.0:
            raise ValueError("Apple catalog searches allow at most two requests per second.")
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._cache_days = cache_days

    def search_original_albums(
        self,
        *,
        title: str,
        artist: str,
        limit: int = 5,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[WikidataOriginalAlbumMatch, ...]:
        """Return exact track/artist matches with artist-owned, non-single collections.

        0.7.29: a title or artist Apple cannot be asked about (blank, longer than 300
        characters, or holding a control character) means Apple has no answer: nothing is
        requested and no match is returned. It used to raise ``ProviderResponseError`` before
        any request, which Deep Research reported as "A structured catalog returned an invalid
        original-album response." and closed the catalog lookup ``failed_terminal``: Prince of
        Egypt "Humanity" credits 29 performers in 465 characters (483 at MusicBrainz), and
        Wikidata and Deezer had answered with no match.
        """

        safe_title = _query_text(title)
        safe_artist = _query_text(artist)
        if not 1 <= limit <= 10:
            raise ValueError("Apple catalog result limit must be 1-10.")
        if safe_title is None or safe_artist is None:
            return ()
        timestamp = _as_utc(self._now())
        identity = hashlib.sha256(
            f"{_catalog_key(safe_title)}\0{_catalog_key(safe_artist)}\0{limit}".encode()
        ).hexdigest()
        # v6 verifies song-titled LPs against collection-level facts. Apple track search can
        # expose a recording-era date on a much later package, so the track result alone cannot
        # decide between a legitimate self-titled album and a later catalog collection.
        cache_key = f"original-album-track-search:v7:{identity}"
        cached = self._cache.get(provider="itunes", key=cache_key, now=timestamp)
        if cached is not None:
            return _parse_cached_original_album_matches(
                cached.payload,
                retrieved_at=cached.retrieved_at,
                limit=limit,
                expected_title=safe_title,
                expected_artist=safe_artist,
            )

        url = (
            _SEARCH_URL
            + "?"
            + urlencode(
                {
                    "term": f"{safe_artist} {safe_title}",
                    "media": "music",
                    "entity": "song",
                    "limit": str(_MAX_RESULTS),
                    "country": "US",
                }
            )
        )
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=url,
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        matches = _parse_original_album_results(
            payload,
            expected_title=safe_title,
            expected_artist=safe_artist,
            retrieved_at=timestamp,
            from_cache=False,
            limit=_MAX_RESULTS,
        )
        if any(
            match.duration_ms is not None or _catalog_key(match.album) == _catalog_key(safe_title)
            for match in matches
        ):
            collection_ids = ",".join(
                match.album_entity_id.removeprefix("itunes-collection-") for match in matches
            )
            lookup_payload = self._http_client.request_json(
                HttpRequest(
                    method="GET",
                    url=_LOOKUP_URL + "?" + urlencode({"id": collection_ids, "country": "US"}),
                    headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                    body=None,
                    timeout=20,
                    is_cancelled=is_cancelled,
                )
            )
            matches = _verify_original_album_collection_facts(
                matches,
                lookup_payload,
                expected_artist=safe_artist,
                limit=limit,
            )
        else:
            matches = matches[:limit]
        cache_record = self._cache.upsert(
            provider="itunes",
            key=cache_key,
            payload={
                "matches": [
                    {
                        "song_entity_id": match.song_entity_id,
                        "title": match.title,
                        "artist": match.artist,
                        "album_entity_id": match.album_entity_id,
                        "album": match.album,
                        "release_date": match.release_date,
                        "genre": match.genre,
                        "provider_url": match.provider_url,
                        "duration_ms": match.duration_ms,
                        "collection_verified": match.collection_verified,
                    }
                    for match in matches
                ]
            },
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return tuple(
            WikidataOriginalAlbumMatch(
                song_entity_id=match.song_entity_id,
                title=match.title,
                artist=match.artist,
                album_entity_id=match.album_entity_id,
                album=match.album,
                musicbrainz_release_group_id=None,
                retrieved_at=cache_record.retrieved_at,
                from_cache=False,
                release_date=match.release_date,
                genre=match.genre,
                provider_key=match.provider_key,
                provider_name=match.provider_name,
                provider_url=match.provider_url,
                duration_ms=match.duration_ms,
                collection_verified=match.collection_verified,
            )
            for match in matches
        )


def _parse_original_album_results(
    payload: Mapping[str, object],
    *,
    expected_title: str,
    expected_artist: str,
    retrieved_at: datetime,
    from_cache: bool,
    limit: int,
) -> tuple[WikidataOriginalAlbumMatch, ...]:
    raw_count = payload.get("resultCount")
    raw_results = payload.get("results")
    if (
        isinstance(raw_count, bool)
        or not isinstance(raw_count, int)
        or raw_count < 0
        or raw_count > _MAX_RESULTS
        or not isinstance(raw_results, list)
        or len(raw_results) > _MAX_RESULTS
    ):
        raise ProviderResponseError("Apple catalog response returned too many or invalid results.")
    matches: list[WikidataOriginalAlbumMatch] = []
    seen_collections: set[int] = set()
    for raw in raw_results:
        if not isinstance(raw, Mapping):
            raise ProviderResponseError("Apple catalog result is invalid.")
        if raw.get("wrapperType") != "track" or raw.get("kind") != "song":
            continue
        track_title = _bounded_text(raw.get("trackName"), "Apple catalog track")
        # A nonmatching search hit is not evidence. Do not let its unrelated credits
        # invalidate other exact matches; all fields of eligible hits still fail closed.
        if not _track_title_matches(track_title, expected_title):
            continue
        track_id = _positive_catalog_id(raw.get("trackId"), "track")
        collection_id = _positive_catalog_id(raw.get("collectionId"), "collection")
        track_artist = _bounded_text(raw.get("artistName"), "Apple catalog artist")
        album = _bounded_text(raw.get("collectionName"), "Apple catalog album")
        collection_artist = raw.get("collectionArtistName")
        if collection_artist is not None:
            collection_artist = _bounded_text(collection_artist, "Apple collection artist")
        track_count = raw.get("trackCount")
        if (
            isinstance(track_count, bool)
            or not isinstance(track_count, int)
            or not 1 <= track_count <= 1_000
        ):
            raise ProviderResponseError("Apple catalog track count is invalid.")
        disc_count = raw.get("discCount", 1)
        if (
            isinstance(disc_count, bool)
            or not isinstance(disc_count, int)
            or not 1 <= disc_count <= 100
        ):
            raise ProviderResponseError("Apple catalog disc count is invalid.")
        if (
            not _artist_credit_matches(track_artist, expected_artist)
            or (
                collection_artist is not None
                and not _artist_credit_matches(collection_artist, expected_artist)
            )
            or track_count <= 3
            or disc_count > 2
            or _looks_like_compilation_collection(album)
            or collection_id in seen_collections
        ):
            continue
        provider_url = _validated_provider_url(
            raw.get("collectionViewUrl"), collection_id=collection_id
        )
        release_date = _itunes_release_date(raw.get("releaseDate"))
        genre = raw.get("primaryGenreName")
        clean_genre = None if genre is None else _bounded_text(genre, "Apple catalog genre")
        seen_collections.add(collection_id)
        matches.append(
            WikidataOriginalAlbumMatch(
                song_entity_id=f"itunes-track-{track_id}",
                title=track_title,
                artist=track_artist,
                album_entity_id=f"itunes-collection-{collection_id}",
                album=album,
                musicbrainz_release_group_id=None,
                retrieved_at=_as_utc(retrieved_at),
                from_cache=from_cache,
                release_date=release_date,
                genre=clean_genre,
                provider_key="itunes",
                provider_name="Apple Music catalog",
                provider_url=provider_url,
                duration_ms=_catalog_duration_ms(raw.get("trackTimeMillis")),
            )
        )
    matches.sort(
        key=lambda match: (
            _edition_collection_penalty(match.album),
            match.release_date or "9999-99-99",
            match.album.casefold(),
            match.album_entity_id,
        )
    )
    return tuple(matches[:limit])


def _verify_original_album_collection_facts(
    matches: tuple[WikidataOriginalAlbumMatch, ...],
    payload: Mapping[str, object],
    *,
    expected_artist: str,
    limit: int,
) -> tuple[WikidataOriginalAlbumMatch, ...]:
    """Use collection dates to distinguish an original LP from later track packaging."""

    raw_count = payload.get("resultCount")
    raw_results = payload.get("results")
    if (
        isinstance(raw_count, bool)
        or not isinstance(raw_count, int)
        or raw_count < 0
        or raw_count > _MAX_RESULTS
        or not isinstance(raw_results, list)
        or len(raw_results) > _MAX_RESULTS
    ):
        raise ProviderResponseError("Apple collection lookup returned invalid results.")
    by_collection = {match.album_entity_id: match for match in matches}
    verified: list[WikidataOriginalAlbumMatch] = []
    seen: set[str] = set()
    for raw in raw_results:
        if not isinstance(raw, Mapping):
            raise ProviderResponseError("Apple collection lookup result is invalid.")
        if raw.get("wrapperType") != "collection" or raw.get("collectionType") != "Album":
            continue
        collection_id = _positive_catalog_id(raw.get("collectionId"), "collection")
        album_entity_id = f"itunes-collection-{collection_id}"
        match = by_collection.get(album_entity_id)
        if match is None or album_entity_id in seen:
            continue
        album = _bounded_text(raw.get("collectionName"), "Apple catalog album")
        artist = _bounded_text(raw.get("artistName"), "Apple catalog artist")
        track_count = raw.get("trackCount")
        if (
            isinstance(track_count, bool)
            or not isinstance(track_count, int)
            or not 4 <= track_count <= 1_000
            or _catalog_key(album) != _catalog_key(match.album)
            or not _artist_credit_matches(artist, expected_artist)
            or _looks_like_compilation_collection(album)
        ):
            continue
        provider_url = _validated_provider_url(
            raw.get("collectionViewUrl"), collection_id=collection_id
        )
        seen.add(album_entity_id)
        verified.append(
            replace(
                match,
                album=album,
                release_date=_itunes_release_date(raw.get("releaseDate")),
                provider_url=provider_url,
                collection_verified=True,
            )
        )
    verified.sort(
        key=lambda match: (
            _edition_collection_penalty(match.album),
            match.release_date or "9999-99-99",
            match.album.casefold(),
            match.album_entity_id,
        )
    )
    return tuple(verified[:limit])


def _parse_cached_original_album_matches(
    payload: Mapping[str, object],
    *,
    retrieved_at: datetime,
    limit: int,
    expected_title: str,
    expected_artist: str,
) -> tuple[WikidataOriginalAlbumMatch, ...]:
    raw_matches = payload.get("matches")
    if not isinstance(raw_matches, list) or len(raw_matches) > limit:
        raise ProviderResponseError("Cached Apple original-album matches are invalid.")
    matches: list[WikidataOriginalAlbumMatch] = []
    for raw in raw_matches:
        if not isinstance(raw, Mapping):
            raise ProviderResponseError("Cached Apple original-album match is invalid.")
        song_id = _itunes_cache_identity(raw.get("song_entity_id"), prefix="itunes-track-")
        album_id = _itunes_cache_identity(raw.get("album_entity_id"), prefix="itunes-collection-")
        collection_id = int(album_id.removeprefix("itunes-collection-"))
        provider_url = _validated_provider_url(raw.get("provider_url"), collection_id=collection_id)
        genre = raw.get("genre")
        match = WikidataOriginalAlbumMatch(
            song_entity_id=song_id,
            title=_bounded_text(raw.get("title"), "cached Apple track"),
            artist=_bounded_text(raw.get("artist"), "cached Apple artist"),
            album_entity_id=album_id,
            album=_bounded_text(raw.get("album"), "cached Apple album"),
            musicbrainz_release_group_id=None,
            retrieved_at=_as_utc(retrieved_at),
            from_cache=True,
            release_date=_itunes_cached_release_date(raw.get("release_date")),
            genre=(None if genre is None else _bounded_text(genre, "cached Apple genre")),
            provider_key="itunes",
            provider_name="Apple Music catalog",
            provider_url=provider_url,
            duration_ms=_catalog_duration_ms(raw.get("duration_ms")),
            collection_verified=raw.get("collection_verified") is True,
        )
        if (
            _track_title_matches(match.title, expected_title)
            and _artist_catalog_similarity(match.artist, expected_artist) >= 0.90
            and not _looks_like_compilation_collection(match.album)
        ):
            matches.append(match)
    matches.sort(
        key=lambda match: (
            _edition_collection_penalty(match.album),
            match.release_date or "9999-99-99",
            match.album.casefold(),
            match.album_entity_id,
        )
    )
    return tuple(matches[:limit])


def _catalog_duration_ms(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= 86_400_000:
        raise ProviderResponseError("Apple catalog track duration is invalid.")
    return value


def _itunes_cache_identity(value: object, *, prefix: str) -> str:
    if not isinstance(value, str) or not value.startswith(prefix):
        raise ProviderResponseError("Cached Apple catalog identity is invalid.")
    suffix = value.removeprefix(prefix)
    if not suffix.isascii() or not suffix.isdigit() or not 1 <= int(suffix) < 2**63:
        raise ProviderResponseError("Cached Apple catalog identity is invalid.")
    return value


def _itunes_cached_release_date(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) != 10:
        raise ProviderResponseError("Cached Apple catalog release date is invalid.")
    return _itunes_release_date(value)


def _positive_catalog_id(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value < 2**63:
        raise ProviderResponseError(f"Apple catalog {label} identity is invalid.")
    return value


def _itunes_release_date(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) < 10:
        raise ProviderResponseError("Apple catalog release date is invalid.")
    candidate = value[:10]
    try:
        datetime.strptime(candidate, "%Y-%m-%d")
    except ValueError as error:
        raise ProviderResponseError("Apple catalog release date is invalid.") from error
    return candidate


def _catalog_similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, _catalog_key(left), _catalog_key(right)).ratio()


def _search_terms(*, artist: str, album: str | None, title: str | None) -> tuple[str, str]:
    safe_artist = _bounded_text(artist, "iTunes artist")
    subject = album.strip() if album and album.strip() else title.strip() if title else ""
    safe_subject = _bounded_text(subject, "iTunes album or title")
    return safe_artist, safe_subject


def _parse_results(
    payload: Mapping[str, object],
    *,
    expected_artist: str,
    expected_subject: str,
    allow_tracks: bool = False,
    require_artist_match: bool = True,
    reviewer_album: bool = False,
) -> tuple[CoverArtImage, ...]:
    """Album results that match the cues; ``reviewer_album`` matches titles by
    ``album_titles_match`` and lists the act's likeliest albums first (0.7.30)."""

    raw_count = payload.get("resultCount")
    raw_results = payload.get("results")
    if (
        isinstance(raw_count, bool)
        or not isinstance(raw_count, int)
        or raw_count < 0
        or raw_count > _MAX_RESULTS
        or not isinstance(raw_results, list)
        or len(raw_results) > _MAX_RESULTS
    ):
        raise ProviderResponseError("iTunes artwork response returned too many or invalid results.")
    images: list[CoverArtImage] = []
    seen: set[int] = set()
    for raw in raw_results:
        if not isinstance(raw, Mapping):
            raise ProviderResponseError("iTunes artwork result is invalid.")
        album_result = (
            raw.get("wrapperType") == "collection" and raw.get("collectionType") == "Album"
        )
        track_result = (
            allow_tracks and raw.get("wrapperType") == "track" and raw.get("kind") == "song"
        )
        if not album_result and not track_result:
            continue
        collection_id = raw.get("collectionId")
        if (
            isinstance(collection_id, bool)
            or not isinstance(collection_id, int)
            or collection_id < 1
            or collection_id >= 2**63
        ):
            raise ProviderResponseError("iTunes artwork collection identity is invalid.")
        artist = _bounded_text(raw.get("artistName"), "iTunes artist")
        album = _bounded_text(raw.get("collectionName"), "iTunes album")
        thumbnail = _validated_artwork_url(raw.get("artworkUrl100"))
        provider_url = _validated_provider_url(
            raw.get("collectionViewUrl"), collection_id=collection_id
        )
        image_url = _full_resolution_artwork_url(thumbnail)
        preview = _preview_artwork_url(thumbnail)
        if collection_id in seen:
            raise ProviderResponseError("iTunes artwork response repeated a collection.")
        seen.add(collection_id)
        if not _semantic_match(
            artist=artist,
            album=album,
            expected_artist=expected_artist,
            expected_subject=expected_subject,
            require_artist_match=require_artist_match,
            reviewer_album=reviewer_album,
        ):
            continue
        images.append(
            CoverArtImage(
                image_id=collection_id,
                image_url=image_url,
                thumbnail_urls=_thumbnail_renditions(thumbnail, preview),
                types=("Front",),
                front=True,
                back=False,
                approved=True,
                comment=f"{artist} · {album}",
                provider_key="itunes",
                provider_name="Apple iTunes",
                provider_url=provider_url,
                explicitness=_explicitness(raw.get("collectionExplicitness")),
            )
        )
    if reviewer_album and not require_artist_match:
        expected_words = set(_catalog_key(expected_artist).split())
        images.sort(
            key=lambda image: (
                -len(
                    expected_words.intersection(
                        _catalog_key(_comment_part(image.comment, 0)).split()
                    )
                )
            )
        )
    return tuple(images)


def _parse_track_artwork_results(
    payload: Mapping[str, object],
    *,
    expected_artist: str,
    expected_title: str,
) -> tuple[CoverArtImage, ...]:
    """Recover an original-album cover from an exact song result.

    This is the last bounded catalog fallback. It validates the recording identity first, then
    uses that result's collection artwork; comparing the collection title with the song title
    would incorrectly discard normal albums such as *If You Can Believe Your Eyes and Ears*.
    """

    raw_count = payload.get("resultCount")
    raw_results = payload.get("results")
    if (
        isinstance(raw_count, bool)
        or not isinstance(raw_count, int)
        or raw_count < 0
        or raw_count > _MAX_RESULTS
        or not isinstance(raw_results, list)
        or len(raw_results) > _MAX_RESULTS
    ):
        raise ProviderResponseError("iTunes artwork response returned too many or invalid results.")
    images: list[CoverArtImage] = []
    seen: set[int] = set()
    for raw in raw_results:
        if not isinstance(raw, Mapping):
            raise ProviderResponseError("iTunes artwork result is invalid.")
        if raw.get("wrapperType") != "track" or raw.get("kind") != "song":
            continue
        collection_id = _positive_catalog_id(raw.get("collectionId"), "collection")
        artist = _bounded_text(raw.get("artistName"), "iTunes artist")
        title = _bounded_text(raw.get("trackName"), "iTunes track")
        album = _bounded_text(raw.get("collectionName"), "iTunes album")
        collection_artist = raw.get("collectionArtistName")
        if collection_artist is not None:
            collection_artist = _bounded_text(collection_artist, "iTunes collection artist")
        track_count = raw.get("trackCount")
        if (
            isinstance(track_count, bool)
            or not isinstance(track_count, int)
            or not 1 <= track_count <= 1_000
        ):
            raise ProviderResponseError("Apple catalog track count is invalid.")
        if (
            collection_id in seen
            or not _track_title_matches(title, expected_title)
            or not _artist_credit_matches(artist, expected_artist)
            or (
                collection_artist is not None
                and not _artist_credit_matches(collection_artist, expected_artist)
            )
            or track_count <= 3
            or _catalog_key(album) == _catalog_key(title)
            or _looks_like_compilation_collection(album)
        ):
            continue
        thumbnail = _validated_artwork_url(raw.get("artworkUrl100"))
        provider_url = _validated_provider_url(
            raw.get("collectionViewUrl"), collection_id=collection_id
        )
        seen.add(collection_id)
        images.append(
            CoverArtImage(
                image_id=collection_id,
                image_url=_full_resolution_artwork_url(thumbnail),
                thumbnail_urls=_thumbnail_renditions(thumbnail, _preview_artwork_url(thumbnail)),
                explicitness=_explicitness(raw.get("collectionExplicitness")),
                types=("Front",),
                front=True,
                back=False,
                approved=True,
                comment=f"{artist} · {album}",
                provider_key="itunes",
                provider_name="Apple iTunes",
                provider_url=provider_url,
            )
        )
    return tuple(images)


def _validated_artwork_url(value: object) -> str:
    if not isinstance(value, str) or len(value) > 2_048:
        raise ProviderResponseError("iTunes artwork URL is invalid.")
    parsed = urlsplit(value)
    host = (parsed.hostname or "").casefold()
    if (
        parsed.scheme.casefold() != "https"
        or not host.endswith(".mzstatic.com")
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in {None, 443}
        or not provider_artwork_url_permitted("itunes", value)
        or parsed.query
        or parsed.fragment
        or not parsed.path.casefold().endswith((".jpg", ".jpeg", ".png", ".webp"))
    ):
        raise ProviderResponseError("iTunes artwork URL is invalid.")
    return value


def _validated_provider_url(value: object, *, collection_id: int) -> str:
    if not isinstance(value, str) or len(value) > 2_048:
        raise ProviderResponseError("iTunes artwork provider URL is invalid.")
    parsed = urlsplit(value)
    if (
        parsed.scheme.casefold() != "https"
        or (parsed.hostname or "").casefold() != "music.apple.com"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in {None, 443}
        or "/album/" not in parsed.path
        or not parsed.path.rstrip("/").endswith(f"/{collection_id}")
        or ".." in parsed.path.split("/")
        or parsed.fragment
    ):
        raise ProviderResponseError("iTunes artwork provider URL is invalid.")
    query = parse_qs(parsed.query, keep_blank_values=True)
    if not set(query).issubset({"i", "uo"}):
        raise ProviderResponseError("iTunes artwork provider URL is invalid.")
    if "uo" in query and query["uo"] != ["4"]:
        raise ProviderResponseError("iTunes artwork provider URL is invalid.")
    track_values = query.get("i")
    if track_values is not None and (
        len(track_values) != 1
        or not track_values[0].isascii()
        or not track_values[0].isdigit()
        or not 1 <= int(track_values[0]) < 2**63
    ):
        raise ProviderResponseError("iTunes artwork provider URL is invalid.")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def _semantic_match(
    *,
    artist: str,
    album: str,
    expected_artist: str,
    expected_subject: str,
    require_artist_match: bool = True,
    reviewer_album: bool = False,
) -> bool:
    artist_matches = _artist_credit_matches(artist, expected_artist)
    if require_artist_match and not artist_matches:
        return False
    actual = _catalog_key(album)
    expected = _catalog_key(expected_subject)
    actual_without_article = actual.removeprefix("the ")
    expected_without_article = expected.removeprefix("the ")
    # Album-only widening is useful for projects and alternate credits, but a generic one-word
    # title (for example "Addict") must never admit another artist's unrelated album.
    if not require_artist_match and not artist_matches and len(expected.split()) < 2:
        return False
    if reviewer_album:
        # 0.7.30: a reviewer-named album, by the title identity artwork ranking uses.
        return album_titles_match(album, expected_subject)
    if actual_without_article == expected_without_article or actual_without_article in {
        f"{expected_without_article} single",
        f"{expected_without_article} ep",
    }:
        return True
    if not actual.startswith(f"{expected} "):
        return False
    qualifier = actual[len(expected) :].strip()
    return any(marker in qualifier for marker in _EDITION_QUALIFIERS)


def _full_resolution_artwork_url(thumbnail: str) -> str:
    """Derive Apple's validated original-sized catalog image from its thumbnail URL."""

    return _sized_artwork_url(thumbnail, _FULL_ARTWORK_DIMENSION) or thumbnail


def _preview_artwork_url(thumbnail: str) -> str | None:
    """Apple's 600 px rendition of a 100 px catalog thumbnail (0.7.69), or None."""

    return _sized_artwork_url(thumbnail, _PREVIEW_ARTWORK_DIMENSION)


def _sized_artwork_url(thumbnail: str, dimension: int) -> str | None:
    parsed = urlsplit(thumbnail)
    directory, separator, filename = parsed.path.rpartition("/")
    if not separator or not filename.startswith("100x100"):
        return None
    sized_filename = f"{dimension}x{dimension}" + filename[len("100x100") :]
    sized_url = urlunsplit((parsed.scheme, parsed.netloc, f"{directory}/{sized_filename}", "", ""))
    return _validated_artwork_url(sized_url)


def _thumbnail_renditions(thumbnail: str, preview: str | None) -> tuple[tuple[str, str], ...]:
    """The 100 px thumbnail and, when derivable, the 600 px preview rendition (0.7.69)."""

    if preview is None or preview == thumbnail:
        return (("100", thumbnail),)
    return (("100", thumbnail), (str(_PREVIEW_ARTWORK_DIMENSION), preview))


def _explicitness(value: object) -> ArtworkExplicitness | None:
    """Apple's collectionExplicitness as the image's explicitness (0.7.69); unknown: None."""

    if not isinstance(value, str):
        return None
    mapped = _COLLECTION_EXPLICITNESS.get(value.strip().casefold())
    if mapped == "explicit":
        return "explicit"
    if mapped == "clean":
        return "clean"
    if mapped == "not_explicit":
        return "not_explicit"
    return None


def _explicitness_payload(image: CoverArtImage) -> dict[str, str]:
    """The cached collectionExplicitness of an image, in Apple's terms (0.7.69)."""

    term = _EXPLICITNESS_TERMS.get(image.explicitness or "")
    return {} if term is None else {"collectionExplicitness": term}


def _catalog_key(value: str) -> str:
    normalized = (
        unicodedata.normalize("NFKD", value).casefold().replace("&", " and ").replace("+", " and ")
    )
    return " ".join(
        "".join(character if character.isalnum() else " " for character in normalized).split()
    )


def _artist_catalog_similarity(left: str, right: str) -> float:
    def artist_key(value: str) -> str:
        key = _catalog_key(value)
        return key.removeprefix("the ")

    return SequenceMatcher(None, artist_key(left), artist_key(right)).ratio()


def _artist_credit_matches(actual: str, expected: str) -> bool:
    """Match a primary artist even when a catalog appends explicit collaborators."""

    if _artist_catalog_similarity(actual, expected) >= 0.90:
        return True
    primary_credit = re.split(
        r"\s*(?:,|&|\bfeat(?:uring)?\.?\b|\bft\.?\b)\s*",
        actual,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    return _artist_catalog_similarity(primary_credit, expected) >= 0.90


def _looks_like_compilation_collection(album: str) -> bool:
    normalized = _catalog_key(album)
    return (
        normalized.startswith("hits ")
        or re.search(r"\b\d+\s+from\s+\d+\b", normalized) is not None
        or re.search(r"\bhits\b", normalized) is not None
        or re.search(r"\boriginal\b.*\brecordings\b", normalized) is not None
        or re.search(r"\b100$", normalized) is not None
        or re.search(r"\bep$", normalized) is not None
        or _COUNTED_YEARS_OF_COLLECTION.search(normalized) is not None
        or normalized
        in {
            "hits",
            "icon",
            "playlist",
            "the collection",
            "the singles",
        }
        or any(marker in normalized for marker in _COMPILATION_COLLECTION_MARKERS)
    )


def _edition_collection_penalty(album: str) -> int:
    normalized = _catalog_key(album)
    return int(any(qualifier in normalized for qualifier in _EDITION_QUALIFIERS))


def _track_title_matches(actual_title: str, expected_title: str) -> bool:
    actual = _catalog_key(actual_title)
    expected = _catalog_key(expected_title)
    if _catalog_similarity(actual, expected) >= 0.94:
        return True
    for qualifier in sorted(_TRACK_VARIANT_QUALIFIERS, key=len, reverse=True):
        suffix = f" {qualifier}"
        if (
            actual.endswith(suffix)
            and _catalog_similarity(actual.removesuffix(suffix), expected) >= 0.94
        ):
            return True
    return False


def _bounded_text(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise ProviderResponseError(f"{label} is invalid.")
    normalized = " ".join(value.split())
    if not normalized or len(normalized) > _MAX_TEXT or any(ord(char) < 32 for char in normalized):
        raise ProviderResponseError(f"{label} is invalid.")
    return normalized


def _query_text(value: object) -> str | None:
    """A title or artist Apple's search can be asked about, or None (0.7.29)."""

    try:
        return _bounded_text(value, "Apple catalog query")
    except ProviderResponseError:
        return None


def _comment_part(comment: str | None, index: int) -> str:
    if not comment:
        return "Unknown"
    values = comment.split(" · ", maxsplit=1)
    return values[index] if index < len(values) else "Unknown"


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
