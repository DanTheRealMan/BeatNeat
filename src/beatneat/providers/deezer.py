"""Credential-free Deezer album artwork discovery with strict recording identity checks."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import cast
from urllib.parse import urlencode, urlsplit, urlunsplit

from beatneat import __version__
from beatneat.domain.album_title import album_titles_match, ascii_quotes
from beatneat.providers.artwork_policy import provider_artwork_url_permitted
from beatneat.providers.cache import ProviderCache
from beatneat.providers.coverartarchive import ArtworkExplicitness, CoverArtImage
from beatneat.providers.http import HttpRequest, JsonHttpClient, ProviderResponseError

_SEARCH_ALBUM_URL = "https://api.deezer.com/search/album"
_SEARCH_TRACK_URL = "https://api.deezer.com/search"
_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_MAX_RESULTS = 25
_REQUEST_TIMEOUT_SECONDS = 12
_NEGATIVE_CACHE_HOURS = 6
# 0.8.36 (part RC): characters Deezer's search reads as syntax (a quoted phrase, a ``name:``
# filter), taken out of the plain words of a query.
_QUERY_SYNTAX = re.compile(r"[\"“”:]")
_COMPILATION_MARKERS = (
    "best of",
    "greatest hits",
    "collection",
    "compilation",
    "anthology",
    "essential",
    "super hits",
    "number ones",
    "various artists",
)


class DeezerArtworkGateway:
    """Find exact-album art, then a non-compilation exact-recording album fallback."""

    provider_name = "Deezer album"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int | None = 30,
    ) -> None:
        if cache_days is not None and cache_days < 1:
            raise ValueError("Deezer artwork cache duration must be at least one day.")
        if http_client.requests_per_second > 2.0:
            raise ValueError("Deezer artwork searches allow at most two requests per second.")
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._cache_days = cache_days

    def search(
        self,
        *,
        artist: str,
        album: str | None,
        title: str | None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]:
        safe_artist = _bounded_text(artist, "Deezer artist")
        safe_album = _bounded_optional_text(album, "Deezer album")
        safe_title = _bounded_optional_text(title, "Deezer title")
        if safe_album is None and safe_title is None:
            raise ValueError("Deezer artwork search requires an album or track title.")
        timestamp = _utc(self._now())
        material = f"{safe_artist}\0{safe_album or ''}\0{safe_title or ''}".casefold().encode()
        # v2 (0.8.36): plain-word queries; v1 kept the artist filter's empty answers.
        cache_key = "artwork-search:v2:" + hashlib.sha256(material).hexdigest()
        cached = self._cache.get(provider="deezer", key=cache_key, now=timestamp)
        if cached is not None:
            cached_images = _parse_cached_images(cached.payload)
            if cached_images or timestamp - _utc(cached.retrieved_at) < timedelta(
                hours=_NEGATIVE_CACHE_HOURS
            ):
                return cached_images

        images: tuple[CoverArtImage, ...] = ()
        if safe_album is not None:
            album_payload = self._request(
                _SEARCH_ALBUM_URL,
                query=deezer_search_words(safe_artist, safe_album),
                is_cancelled=is_cancelled,
            )
            images = _parse_album_results(
                album_payload,
                expected_artist=safe_artist,
                expected_album=safe_album,
            )
        if not images and safe_title is not None:
            track_payload = self._request(
                _SEARCH_TRACK_URL,
                query=deezer_search_words(safe_artist, safe_title),
                is_cancelled=is_cancelled,
            )
            images = _parse_track_results(
                track_payload,
                expected_artist=safe_artist,
                expected_title=safe_title,
            )

        self._cache.upsert(
            provider="deezer",
            key=cache_key,
            payload=_cache_payload(images),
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

        No track fallback runs for a reviewer-supplied album (it would find another album with
        the song). Titles match by ``album_titles_match``; without an album of the act's, the
        album-title search keeps every act's album of that title (a title of at least two
        words), the act's likeliest first, and the caller's another-act guard drops the others'
        albums.
        """

        safe_artist = _bounded_text(artist, "Deezer artist")
        safe_album = _bounded_text(album, "Deezer album")
        timestamp = _utc(self._now())
        material = f"{safe_artist}\0{safe_album}".casefold().encode()
        cache_key = "reviewer-album-search:v2:" + hashlib.sha256(material).hexdigest()
        cached = self._cache.get(provider="deezer", key=cache_key, now=timestamp)
        if cached is not None:
            cached_images = _parse_cached_images(cached.payload)
            if cached_images or timestamp - _utc(cached.retrieved_at) < timedelta(
                hours=_NEGATIVE_CACHE_HOURS
            ):
                return cached_images
        images = _parse_reviewer_album_results(
            self._request(
                _SEARCH_ALBUM_URL,
                query=deezer_search_words(ascii_quotes(safe_artist), ascii_quotes(safe_album)),
                is_cancelled=is_cancelled,
            ),
            expected_artist=safe_artist,
            expected_album=safe_album,
            require_artist_match=True,
        )
        if not images and len(_key(safe_album).split()) >= 2:
            images = _parse_reviewer_album_results(
                self._request(
                    _SEARCH_ALBUM_URL,
                    query=f'album:"{ascii_quotes(safe_album)}"',
                    is_cancelled=is_cancelled,
                ),
                expected_artist=safe_artist,
                expected_album=safe_album,
                require_artist_match=False,
            )
        self._cache.upsert(
            provider="deezer",
            key=cache_key,
            payload=_cache_payload(images),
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

    def _request(
        self,
        endpoint: str,
        *,
        query: str,
        is_cancelled: Callable[[], bool] | None,
    ) -> Mapping[str, object]:
        return self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=endpoint + "?" + urlencode({"q": query, "limit": str(_MAX_RESULTS)}),
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=_REQUEST_TIMEOUT_SECONDS,
                is_cancelled=is_cancelled,
            )
        )


def deezer_search_words(*parts: str) -> str:
    """A Deezer search for an act's album or song, as plain words (0.8.36, part RC).

    Deezer's ``artist:"..."`` filter finds nothing: measured 2026-11-21, ``artist:"daft punk"
    track:"one more time"`` and ``artist:"daft punk" album:"discovery"`` answer no result, and
    ``artist:"fleetwood mac" album:"rumours"`` answers another act's album first; plain words
    beside a filter are ignored. The act's and the title's plain words find the release first
    (``daft punk one more time``: 38 results, the song first). Quotes and colons, which Deezer
    reads as syntax, become spaces; the parsers still match each result to the exact act and
    title."""

    return " ".join(_QUERY_SYNTAX.sub(" ", " ".join(parts)).split())


def _parse_album_results(
    payload: Mapping[str, object], *, expected_artist: str, expected_album: str
) -> tuple[CoverArtImage, ...]:
    output: list[CoverArtImage] = []
    for raw in _result_rows(payload):
        album_id = _positive_id(raw.get("id"), "album")
        album = _bounded_text(raw.get("title"), "Deezer album")
        artist = _nested_text(raw.get("artist"), "name", "Deezer artist")
        if not _artist_matches(artist, expected_artist) or _key(album) != _key(expected_album):
            continue
        output.append(_image(raw, album_id=album_id, artist=artist, album=album))
    return _deduplicate(output)


def _parse_reviewer_album_results(
    payload: Mapping[str, object],
    *,
    expected_artist: str,
    expected_album: str,
    require_artist_match: bool,
) -> tuple[CoverArtImage, ...]:
    """Albums titled as the reviewer's album (0.7.30), the act's likeliest first."""

    expected_words = set(_key(expected_artist).replace(" and ", " ").split())
    ranked: list[tuple[int, int, CoverArtImage]] = []
    for position, raw in enumerate(_result_rows(payload)):
        album_id = _positive_id(raw.get("id"), "album")
        album = _bounded_text(raw.get("title"), "Deezer album")
        artist = _nested_text(raw.get("artist"), "name", "Deezer artist")
        matches_artist = _artist_matches(artist, expected_artist)
        if (require_artist_match and not matches_artist) or not album_titles_match(
            album, expected_album
        ):
            continue
        overlap = len(expected_words.intersection(_key(artist).replace(" and ", " ").split()))
        ranked.append(
            (
                -(len(expected_words) + 1 if matches_artist else overlap),
                position,
                _image(raw, album_id=album_id, artist=artist, album=album),
            )
        )
    return _deduplicate([image for _overlap, _position, image in sorted(ranked)])


def _parse_track_results(
    payload: Mapping[str, object], *, expected_artist: str, expected_title: str
) -> tuple[CoverArtImage, ...]:
    output: list[CoverArtImage] = []
    for raw in _result_rows(payload):
        artist = _nested_text(raw.get("artist"), "name", "Deezer artist")
        title = _bounded_text(raw.get("title"), "Deezer title")
        album_value = raw.get("album")
        if not isinstance(album_value, Mapping):
            raise ProviderResponseError("Deezer track album is invalid.")
        album_id = _positive_id(album_value.get("id"), "album")
        album = _bounded_text(album_value.get("title"), "Deezer album")
        if (
            not _artist_matches(artist, expected_artist)
            or not _title_matches(title, expected_title)
            or _looks_like_compilation(album)
            or _key(album) == _key(title)
        ):
            continue
        output.append(_image(album_value, album_id=album_id, artist=artist, album=album))
    return _deduplicate(output)


def _result_rows(payload: Mapping[str, object]) -> tuple[Mapping[str, object], ...]:
    error = payload.get("error")
    if error is not None:
        raise ProviderResponseError("Deezer artwork search returned a provider error.")
    rows = payload.get("data")
    if not isinstance(rows, list) or len(rows) > _MAX_RESULTS:
        raise ProviderResponseError("Deezer artwork response is invalid or too large.")
    if not all(isinstance(row, Mapping) for row in rows):
        raise ProviderResponseError("Deezer artwork result is invalid.")
    return tuple(cast(Mapping[str, object], row) for row in rows)


def _image(raw: Mapping[str, object], *, album_id: int, artist: str, album: str) -> CoverArtImage:
    image_url = _validated_artwork_url(raw.get("cover_xl"))
    provider_url = f"https://www.deezer.com/album/{album_id}"
    return CoverArtImage(
        image_id=album_id,
        image_url=image_url,
        thumbnail_urls=(("1000", image_url),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=f"{artist} · {album}",
        provider_key="deezer",
        provider_name="Deezer album",
        provider_url=provider_url,
        explicitness=_explicitness(raw.get("explicit_lyrics")),
    )


def _explicitness(value: object) -> ArtworkExplicitness | None:
    """An album row's explicit_lyrics as the image's explicitness (0.7.69).

    Deezer lists an album's explicit and clean (edited) editions as two albums of one title; the
    search row's ``explicit_lyrics`` tells them apart. A track result's nested album carries no
    flag, so its image has none.
    """

    if value is True:
        return "explicit"
    if value is False:
        return "not_explicit"
    return None


def _cache_payload(images: tuple[CoverArtImage, ...]) -> Mapping[str, object]:
    return {
        "images": [
            {
                "album_id": image.image_id,
                "image_url": image.image_url,
                "comment": image.comment,
                "provider_url": image.provider_url,
                # 0.7.69: entries cached before it carry no flag.
                **(
                    {}
                    if image.explicitness is None
                    else {"explicit_lyrics": image.explicitness == "explicit"}
                ),
            }
            for image in images
        ]
    }


def _parse_cached_images(payload: Mapping[str, object]) -> tuple[CoverArtImage, ...]:
    rows = payload.get("images")
    if not isinstance(rows, list) or len(rows) > _MAX_RESULTS:
        raise ProviderResponseError("Cached Deezer artwork is invalid.")
    output: list[CoverArtImage] = []
    for raw in rows:
        if not isinstance(raw, Mapping):
            raise ProviderResponseError("Cached Deezer artwork item is invalid.")
        album_id = _positive_id(raw.get("album_id"), "album")
        image_url = _validated_artwork_url(raw.get("image_url"))
        comment = _bounded_text(raw.get("comment"), "Deezer artwork comment")
        provider_url = _validated_provider_url(raw.get("provider_url"), album_id=album_id)
        output.append(
            CoverArtImage(
                image_id=album_id,
                image_url=image_url,
                thumbnail_urls=(("1000", image_url),),
                types=("Front",),
                front=True,
                back=False,
                approved=True,
                comment=comment,
                provider_key="deezer",
                provider_name="Deezer album",
                provider_url=provider_url,
                explicitness=_explicitness(raw.get("explicit_lyrics")),
            )
        )
    return tuple(output)


def _deduplicate(images: list[CoverArtImage]) -> tuple[CoverArtImage, ...]:
    unique: dict[int | str, CoverArtImage] = {}
    for image in images:
        unique.setdefault(image.image_id, image)
    return tuple(unique.values())


def _validated_artwork_url(value: object) -> str:
    if not isinstance(value, str) or len(value) > 2_048:
        raise ProviderResponseError("Deezer artwork URL is invalid.")
    parsed = urlsplit(value)
    if (
        parsed.scheme.casefold() != "https"
        or (parsed.hostname or "").casefold() != "cdn-images.dzcdn.net"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in {None, 443}
        or parsed.query
        or parsed.fragment
        or not parsed.path.casefold().endswith((".jpg", ".jpeg", ".png", ".webp"))
        or not provider_artwork_url_permitted("deezer", value)
    ):
        raise ProviderResponseError("Deezer artwork URL is invalid.")
    return value


def _validated_provider_url(value: object, *, album_id: int) -> str:
    if not isinstance(value, str) or len(value) > 2_048:
        raise ProviderResponseError("Deezer provider URL is invalid.")
    parsed = urlsplit(value)
    if (
        parsed.scheme.casefold() != "https"
        or (parsed.hostname or "").casefold() != "www.deezer.com"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in {None, 443}
        or parsed.query
        or parsed.fragment
        or parsed.path != f"/album/{album_id}"
    ):
        raise ProviderResponseError("Deezer provider URL is invalid.")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def _nested_text(value: object, key: str, label: str) -> str:
    if not isinstance(value, Mapping):
        raise ProviderResponseError(f"{label} object is invalid.")
    return _bounded_text(value.get(key), label)


def _bounded_optional_text(value: str | None, label: str) -> str | None:
    if value is None or not value.strip():
        return None
    return _bounded_text(value, label)


def _bounded_text(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise ProviderResponseError(f"{label} is invalid.")
    clean = " ".join(value.split())
    if not 1 <= len(clean) <= 500:
        raise ProviderResponseError(f"{label} is invalid.")
    return clean


def _positive_id(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value < 2**63:
        raise ProviderResponseError(f"Deezer {label} identity is invalid.")
    return value


def _key(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().casefold()
    return " ".join(
        "".join(character if character.isalnum() else " " for character in folded).split()
    )


def _artist_matches(actual: str, expected: str) -> bool:
    def primary(value: str) -> str:
        return re.split(r"\b(?:feat(?:uring)?|ft)\.?\b", value, maxsplit=1, flags=re.I)[0]

    return _key(actual).replace(" and ", " ") == _key(expected).replace(" and ", " ") or _key(
        primary(actual)
    ).replace(" and ", " ") == _key(primary(expected)).replace(" and ", " ")


def _title_matches(actual: str, expected: str) -> bool:
    actual_key = _key(actual)
    expected_key = _key(expected)
    if actual_key == expected_key:
        return True
    qualifiers = ("remaster", "remastered", "album version", "single version", "radio edit")
    return any(
        actual_key == f"{expected_key} {qualifier}" or expected_key == f"{actual_key} {qualifier}"
        for qualifier in qualifiers
    )


def _looks_like_compilation(album: str) -> bool:
    key = _key(album)
    return any(marker in key for marker in _COMPILATION_MARKERS)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
