"""Decode Last.fm top-tag payloads without networking or persistence."""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from threading import Lock
from urllib.parse import urlencode, urlsplit
from urllib.request import parse_http_list

from beatneat import __version__
from beatneat.domain.genre_text import genre_key
from beatneat.domain.genre_values import MAX_GENRE_NAME_LENGTH
from beatneat.providers.credentials import CredentialResolutionError, CredentialResolver
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    HttpTransport,
    JsonHttpClient,
    ProviderHttpError,
    ProviderResponseError,
)

_MAX_TAGS = 100
_API_HOST = "ws.audioscrobbler.com"
_API_PATH = "/2.0/"
_MAX_RESPONSE_BYTES = 131_072
_MAX_CACHE_ENTRIES = 32
_MAX_CACHE_AGE = timedelta(hours=1)
_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
LASTFM_MAX_REQUESTS_PER_SECOND = 1.0
LASTFM_API_TERMS_URL = "https://www.last.fm/api/tos"
LASTFM_ARTWORK_WARNING = (
    "Last.fm's API terms (sections 4.1 and 5.1.8) don't allow programs to use its images. "
    "If you switch this on, you do so under your own Last.fm key and account."
)
LASTFM_PERSONAL_USE = (
    "You need your own API key and an active Last.fm Pro account. "
    "Small, personal, non-commercial use only."
)

# Enabling the real gateway requires Last.fm's supplied badge and approved placement.
_ATTRIBUTION_APPROVED = False
# The exact-tree public artifact check also requires the owner's decision and written approval.
_PUBLIC_USE_APPROVED = False
LASTFM_TAGS_ATTRIBUTION_HOLD = (
    "Last.fm genre evidence stays off until Last.fm approves the attribution badge "
    f"and where it appears. {LASTFM_PERSONAL_USE} {LASTFM_API_TERMS_URL}"
)


def lastfm_tags_attribution_ready() -> bool:
    """Whether the application can display the provider's approved credit."""
    return _ATTRIBUTION_APPROVED


@dataclass(frozen=True, slots=True)
class LastFmTag:
    name: str
    weighted_count: int | None


@dataclass(frozen=True, slots=True)
class LastFmTopTags:
    tags: tuple[LastFmTag, ...] = ()
    error_code: int | None = None


def _name_key(value: object) -> str:
    return " ".join(value.casefold().split()) if isinstance(value, str) else ""


def _weighted_count(value: object) -> int | None:
    if isinstance(value, str) and 1 <= len(value) <= 3 and value.isascii() and value.isdecimal():
        value = int(value)
    return (
        value
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100
        else None
    )


def _error_code(value: object) -> int | None:
    if isinstance(value, str) and 1 <= len(value) <= 3 and value.isascii() and value.isdecimal():
        value = int(value)
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def parse_lastfm_top_tags(
    payload: Mapping[str, object], *, artist: str, album: str | None = None
) -> LastFmTopTags | None:
    """Keep service order and discard diagnostics, URLs and mismatched response identities."""
    if "error" in payload:
        code = _error_code(payload["error"])
        return LastFmTopTags(error_code=code) if code is not None else None
    top_tags = payload.get("toptags")
    if not isinstance(top_tags, dict):
        return None
    identity, rows = top_tags.get("@attr"), top_tags.get("tag")
    if not isinstance(identity, dict) or not isinstance(rows, list):
        return None
    artist_key = _name_key(artist)
    if not artist_key or _name_key(identity.get("artist")) != artist_key:
        return None
    if album is None:
        if "album" in identity:
            return None
    else:
        album_key = _name_key(album)
        if not album_key or _name_key(identity.get("album")) != album_key:
            return None

    tags: list[LastFmTag] = []
    seen: set[str] = set()
    for row in rows[:_MAX_TAGS]:
        name = row.get("name") if isinstance(row, dict) else None
        if not isinstance(name, str) or len(name) > MAX_GENRE_NAME_LENGTH or not name.isprintable():
            continue
        key = genre_key(name)
        if key and key not in seen:
            seen.add(key)
            tags.append(LastFmTag(name.strip(), _weighted_count(row.get("count"))))
    return LastFmTopTags(tags=tuple(tags))


class LastFmPause:
    """Until when Last.fm asked BeatNeat to wait, for every client that shares it."""

    def __init__(self) -> None:
        self.lock = Lock()
        self.resume_at = datetime.min.replace(tzinfo=UTC)


class LastFmApiTransport:
    """Share Last.fm's rate-limit pause across calls to its pinned API origin."""

    def __init__(
        self,
        transport: HttpTransport,
        *,
        now: Callable[[], datetime],
        pause: LastFmPause | None = None,
    ) -> None:
        self._transport = transport
        self._now = now
        self._pause = pause or LastFmPause()

    def send(self, request: HttpRequest) -> HttpResponse:
        target = urlsplit(request.url)
        if (target.scheme, target.netloc, target.path) != ("https", _API_HOST, _API_PATH) or (
            request.method != "GET" or target.fragment or request.body is not None
        ):
            raise ProviderResponseError("Last.fm API destination was not authorized.")
        with self._pause.lock:
            if self._now() < self._pause.resume_at:
                raise ProviderHttpError(
                    "Last.fm requests are paused after a rate limit.",
                    status=429,
                    retryable=False,
                    rate_limited=True,
                )
        response = self._transport.send(request)
        if response.final_url != request.url:
            raise ProviderResponseError("Last.fm API response destination was not authorized.")
        code = _api_error(response) if 200 <= response.status < 300 else None
        if response.status == 429 or code == 29:
            now = self._now()
            headers = {name.casefold(): value for name, value in response.headers.items()}
            retry = _retry_after(headers.get("retry-after", ""), now)
            with self._pause.lock:
                self._pause.resume_at = max(self._pause.resume_at, retry)
            return replace(response, status=429, body=b"")
        if code in {8, 11, 16}:
            # Last.fm reports temporary failures inside successful HTTP responses.
            return replace(response, status=503, body=b"")
        return response


def _api_error(response: HttpResponse) -> int | None:
    try:
        payload = json.loads(response.body)
    except (ValueError, RecursionError):
        return None
    if not isinstance(payload, dict):
        return None
    return _error_code(payload.get("error"))


def _http_date(raw: str) -> datetime | None:
    try:
        value = parsedate_to_datetime(raw)
        return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)
    except (TypeError, ValueError, OverflowError):
        return None


def _retry_after(header: str, now: datetime) -> datetime:
    value = header.strip()
    if value.isascii() and value.isdecimal():
        if len(value) > 9:
            return datetime.max.replace(tzinfo=UTC)
        return now + timedelta(seconds=int(value))
    return _http_date(value) or now + timedelta(minutes=1)


def _cache_expiry(
    headers: Mapping[str, str], sent_at: datetime, received_at: datetime
) -> datetime | None:
    fields = {name.casefold(): value for name, value in headers.items()}
    if fields.get("vary") or "no-cache" in fields.get("pragma", "").casefold():
        return None
    directives: dict[str, str] = {}
    for part in parse_http_list(fields.get("cache-control", "")):
        name, _, value = part.strip().partition("=")
        key = name.strip().casefold()
        if key in {"no-cache", "no-store"} or (key == "max-age" and key in directives):
            return None
        directives[key] = value.strip()
    date_header = fields.get("date")
    date = received_at if date_header is None else _http_date(date_header)
    if date is None:
        return None
    age = fields.get("age", "0").strip()
    if not age.isascii() or not age.isdecimal() or len(age) > 9:
        return None
    actual_age = max(received_at - date, timedelta(seconds=int(age)), timedelta())
    actual_age += max(received_at - sent_at, timedelta())
    if "max-age" in directives:
        max_age = directives["max-age"]
        if len(max_age) >= 2 and max_age.startswith('"') and max_age.endswith('"'):
            max_age = max_age[1:-1]
        if not max_age.isascii() or not max_age.isdecimal() or len(max_age) > 9:
            return None
        lifetime = timedelta(seconds=int(max_age))
    else:
        expiry = _http_date(fields.get("expires", ""))
        if expiry is None:
            return None
        lifetime = expiry - date
    remaining = min(lifetime - actual_age, _MAX_CACHE_AGE)
    return received_at + remaining if remaining > timedelta() else None


class LastFmTopTagsCache:
    """Keep only fresh parsed evidence in a small process-local cache."""

    def __init__(self) -> None:
        self._entries: OrderedDict[str, tuple[datetime, LastFmTopTags]] = OrderedDict()
        self._lock = Lock()

    def get(self, key: str, now: datetime) -> LastFmTopTags | None:
        with self._lock:
            for expired_key, (expiry, _) in tuple(self._entries.items()):
                if expiry <= now:
                    del self._entries[expired_key]
            entry = self._entries.get(key)
            if entry is None:
                return None
            self._entries.move_to_end(key)
            return entry[1]

    def put(self, key: str, expiry: datetime, result: LastFmTopTags) -> None:
        with self._lock:
            self._entries[key] = (expiry, result)
            self._entries.move_to_end(key)
            if len(self._entries) > _MAX_CACHE_ENTRIES:
                self._entries.popitem(last=False)


class LastFmTopTagsGateway:
    """Request top tags with the user's own key and keep only fresh parsed evidence."""

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        credentials: CredentialResolver,
        credential_reference: str,
        cache: LastFmTopTagsCache,
        now: Callable[[], datetime],
    ) -> None:
        if http_client.requests_per_second > LASTFM_MAX_REQUESTS_PER_SECOND:
            raise ValueError("Last.fm requires a conservatively paced client.")
        self._http_client = http_client
        self._credentials = credentials
        self._credential_reference = credential_reference
        self._cache = cache
        self._now = now

    def lookup(
        self,
        *,
        artist: str,
        album: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> LastFmTopTags:
        if any(
            not cue.isprintable() or not cue.strip() or len(cue) > 300
            for cue in ((artist,) if album is None else (artist, album))
        ):
            raise ValueError("Last.fm needs a usable artist name and, for albums, an album title.")
        if is_cancelled is not None and is_cancelled():
            raise ValueError("Last.fm lookup was cancelled.")
        try:
            key = self._credentials.resolve(self._credential_reference)
        except CredentialResolutionError:
            key = None
        if not key:
            raise ValueError("Add a Last.fm API key in Settings before looking up genres.")
        query = {
            "method": "artist.gettoptags" if album is None else "album.gettoptags",
            "artist": artist,
            "api_key": key,
            "format": "json",
            "autocorrect": "0",
        }
        if album is not None:
            query["album"] = album
        url = f"https://{_API_HOST}{_API_PATH}?{urlencode(query)}"
        cache_key = hashlib.sha256(url.encode("utf-8")).hexdigest()
        sent_at = self._now()
        cached = self._cache.get(cache_key, sent_at)
        if cached is not None:
            return cached
        try:
            payload, headers = self._http_client.request_json_with_headers(
                HttpRequest(
                    method="GET",
                    url=url,
                    headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                    body=None,
                    timeout=8,
                    deadline_seconds=12,
                    maximum_response_bytes=_MAX_RESPONSE_BYTES,
                    is_cancelled=is_cancelled,
                )
            )
        except ProviderHttpError as error:
            if error.rate_limited:
                raise ValueError("Last.fm reached its rate limit. Try again later.") from None
            if error.failure_kind == "cancelled":
                raise ValueError("Last.fm lookup was cancelled.") from None
            raise ValueError("Last.fm could not return genre evidence. Try again later.") from None
        except ProviderResponseError:
            raise ValueError("Last.fm could not return genre evidence. Try again later.") from None
        result = parse_lastfm_top_tags(payload, artist=artist, album=album)
        if result is None:
            raise ValueError("Last.fm could not confirm the artist or album name in its answer.")
        if result.error_code in {6, 7}:
            return LastFmTopTags()
        if result.error_code in {10, 26}:
            raise ValueError("Last.fm rejected the API key. Check it in Settings.")
        if result.error_code is not None:
            raise ValueError("Last.fm could not return genre evidence. Try again later.")
        expiry = _cache_expiry(headers, sent_at, self._now())
        if expiry is not None:
            self._cache.put(cache_key, expiry, result)
        return result
